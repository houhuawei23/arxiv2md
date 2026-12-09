"""Shared IR-document finalization steps used by every ingestion path.

The four input paths (remote HTML, remote LaTeX, local HTML file, local
archive) each acquire their source differently and have different metadata
richness, but they share the same *tail*: emit a ``DocumentIR`` to Markdown
(split into main / references / appendix sidecars) and optionally write the
structured JSON bundle. Before this module existed that tail was copy-pasted
across five call sites with subtle drift (the three local paths forgot to
null ``doc.abstract`` for sidecars, so the abstract leaked into the
references/appendix output). Both steps live here once now.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from arxiv2md_beta.config import get_settings
from arxiv2md_beta.ingestion.query import collect_sections
from arxiv2md_beta.ingestion.results import IngestionMetadata, IngestionResult
from arxiv2md_beta.ir.assets import SvgAsset
from arxiv2md_beta.ir.document import DocumentIR
from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter
from arxiv2md_beta.ir.inlines import ImageRefIR
from arxiv2md_beta.ir.transforms.section_filter import split_ir_sections
from arxiv2md_beta.output.markdown.postprocess import finalize_markdown
from arxiv2md_beta.output.markdown.utils import (
    count_sections,
    create_sections_tree,
    format_token_count,
)
from arxiv2md_beta.params import ConvertParams

# Top-level bullet ("- " / "* " at column 0) marks a reference entry start.
# Continuation / wrapped lines never begin with a bullet at column 0, so this
# reliably segments the list even when wrap lines are un-indented.
_REF_ENTRY_RE = re.compile(r"^(?P<marker>- |\* )(?P<rest>\S)")


def _number_reference_entries(markdown: str, *, include_anchors: bool) -> str:
    r"""Number reference entries ``[1]``, ``[2]``, ... and add ``ref-N`` anchors.

    ar5iv numbers bibitems in bibliography order, which equals the order entries
    appear here, so the Nth entry corresponds to inline ``[N]`` citations and
    the ``#ref-N`` anchors that ``_fix_citation_links`` points at.

    The ``<a id="ref-N"></a>`` anchors are only emitted when *include_anchors*
    is set; otherwise the reference list carries no HTML tags at all.
    """
    lines = markdown.split("\n")
    out: list[str] = []
    n = 0
    for line in lines:
        m = _REF_ENTRY_RE.match(line)
        if m:
            n += 1
            marker = m.group("marker")
            # The source entry may already carry its own [N] (arXiv HTML
            # bibitems include the tag as plain text): keep only the
            # authoritative in-order number, never "[1] [1]".
            rest = re.sub(r"^\[\d+\]\s*", "", line[len(marker) :])
            if include_anchors:
                # Own paragraph, blank-line separated on both sides — glued
                # anchors read as list text in strict parsers (audit5 I-2)
                if out and out[-1].strip():
                    out.append("")
                out.append(f'<a id="ref-{n}"></a>')
                out.append("")
            out.append(f"{marker}[{n}] {rest}")
        else:
            out.append(line)
    return "\n".join(out)


def emit_split_markdown(
    doc: DocumentIR,
    *,
    reference_section_titles: list[str],
    linked_citations: bool = False,
    remove_inline_citations: bool = False,
    include_anchors: bool | None = None,
) -> tuple[str, str | None, str | None]:
    """Emit *doc* into main / references / appendix Markdown sidecars.

    The references and appendix sidecars are emitted with ``abstract`` and
    ``front_matter`` emptied so neither is repeated in every sidecar (audit4
    B3: front_matter used to leak into the sidecars). Emission works on
    shallow ``model_copy`` views — the input document is never mutated.

    Each sidecar is finalized in a single pass (format + clean, including
    optional anchor stripping per ``settings.output.include_anchors``) so the
    returned strings are the final Markdown -- no further postprocessing is
    needed at the CLI layer.
    """
    if include_anchors is None:
        include_anchors = get_settings().output.include_anchors
    emitter = MarkdownEmitter(
        linked_citations=linked_citations,
        remove_inline_citations=remove_inline_citations,
        include_anchors=include_anchors,
    )
    main_irs, ref_irs, app_irs = split_ir_sections(doc.sections, reference_section_titles)

    # Sidecar views drop abstract + front matter (and footnotes, audit6 B2:
    # definitions belong once, with the main content); the emitter only reads
    # those fields, so a shallow copy per view is enough.
    content = finalize_markdown(emitter.emit(doc.model_copy(update={"sections": main_irs})))

    content_references = None
    if ref_irs:
        ref_view = doc.model_copy(update={"sections": ref_irs, "abstract": [], "front_matter": [], "footnotes": []})
        ref_raw = emitter.emit(ref_view)
        if ref_raw.strip():
            ref_final = finalize_markdown(ref_raw)
            content_references = _number_reference_entries(ref_final, include_anchors=include_anchors)

    content_appendix = None
    if app_irs:
        app_view = doc.model_copy(update={"sections": app_irs, "abstract": [], "front_matter": [], "footnotes": []})
        app_raw = emitter.emit(app_view)
        content_appendix = finalize_markdown(app_raw) if app_raw.strip() else None

    return content, content_references, content_appendix


def persist_inline_svgs(doc: DocumentIR, output_dir: Path) -> int:
    """Write inline ``<svg>`` figures collected by the HTML builder to disk.

    The builder carries raw SVG markup in :class:`SvgAsset` nodes (``content``)
    instead of doing file I/O; this is the single persistence point. Each SVG
    is rasterized to PNG first (cairosvg, 2x scale) and the document's image
    references repointed — many Markdown viewers cannot render standalone
    ``.svg`` files. Falls back to writing the raw ``.svg`` when conversion is
    unavailable. Returns the number of assets persisted (PNG or SVG).
    """
    written = 0
    for asset in doc.assets:
        if not isinstance(asset, SvgAsset) or not asset.content:
            continue
        path = output_dir / asset.path
        path.parent.mkdir(parents=True, exist_ok=True)
        png_rel = str(Path(asset.path).with_suffix(".png"))
        png_path = output_dir / png_rel
        if _rasterize_svg(asset.content, png_path):
            _repoint_svg_srcs(doc, asset.path, png_rel)
            written += 1
            continue
        path.write_text(asset.content, encoding="utf-8")
        written += 1
    if written:
        from loguru import logger

        logger.info(f"Persisted {written} inline SVG figure(s) under {output_dir}")
    return written


def _rasterize_svg(svg_content: str, png_path: Path, scale: float = 2.0) -> bool:
    """Render *svg_content* to *png_path*; return True on success.

    LaTeXML panel SVGs embed their labels as HTML/foreignObject (often with
    MathML), which cairosvg cannot draw — it would rasterize only the
    background shapes. Headless Chrome renders the full picture, so it is
    tried first; cairosvg remains the fallback for plain-SVG input and for
    environments without Chrome.
    """
    if _rasterize_svg_chrome(svg_content, png_path, scale):
        return True
    return _rasterize_svg_cairo(svg_content, png_path, scale)


def _rasterize_svg_chrome(svg_content: str, png_path: Path, scale: float) -> bool:
    """Render via headless Chrome/Chromium screenshot; True on success."""
    import re
    import shutil as _shutil
    import subprocess
    import tempfile

    chrome = _shutil.which("google-chrome") or _shutil.which("chromium") or _shutil.which("chromium-browser")
    if not chrome:
        return False
    svg_tag = re.search(r"<svg[^>]*>", svg_content)
    if not svg_tag:
        return False
    # width/height appear in either order (LaTeXML emits height first)
    w = re.search(r'\bwidth="([\d.]+)"', svg_tag.group(0))
    h = re.search(r'\bheight="([\d.]+)"', svg_tag.group(0))
    if not (w and h):
        return False
    width, height = float(w.group(1)), float(h.group(1))
    view_w, view_h = max(1, round(width * scale)), max(1, round(height * scale))
    html = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<style>html,body{margin:0;padding:0;background:#ffffff;}"
        f"svg{{width:{view_w}px !important;height:{view_h}px !important;}}"
        "</style></head><body>" + svg_content + "</body></html>"
    )
    try:
        with tempfile.TemporaryDirectory(prefix="arxiv2md_svg_") as tmp:
            page = Path(tmp) / "page.html"
            page.write_text(html, encoding="utf-8")
            shot = Path(tmp) / "shot.png"
            subprocess.run(
                [
                    chrome,
                    "--headless=new",
                    "--disable-gpu",
                    "--no-sandbox",
                    "--hide-scrollbars",
                    "--default-background-color=FFFFFFFF",
                    f"--screenshot={shot}",
                    f"--window-size={view_w},{view_h}",
                    page.as_uri(),
                ],
                check=True,
                timeout=60,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if not shot.is_file() or shot.stat().st_size == 0:
                return False
            png_path.parent.mkdir(parents=True, exist_ok=True)
            _shutil.copyfile(shot, png_path)
            return True
    except (subprocess.SubprocessError, OSError) as e:
        from loguru import logger

        logger.debug(f"Chrome SVG rasterization unavailable for {png_path.name}: {e}")
        return False


def _rasterize_svg_cairo(svg_content: str, png_path: Path, scale: float) -> bool:
    """Render via cairosvg; True on success (plain-SVG input only)."""
    if "foreignObject" in svg_content:
        # cairosvg cannot draw foreignObject content (HTML/MathML labels) —
        # it would emit a background-only PNG. Writing the raw SVG (which
        # browsers render fine) is the better fallback.
        return False
    try:
        import cairosvg
    except ImportError:
        from loguru import logger

        logger.debug("cairosvg not installed; keeping inline SVG as-is (pip install cairosvg)")
        return False
    try:
        png_path.parent.mkdir(parents=True, exist_ok=True)
        cairosvg.svg2png(bytestring=svg_content.encode("utf-8"), write_to=str(png_path), scale=scale)
        return True
    except Exception as e:  # noqa: BLE001 — a broken SVG must not abort the conversion
        from loguru import logger

        logger.warning(f"SVG→PNG conversion failed for {png_path.name}: {e}; keeping SVG")
        return False


def _repoint_svg_srcs(doc: DocumentIR, old_src: str, new_src: str) -> None:
    """Rewrite every ``ImageRefIR`` pointing at *old_src* to *new_src*.

    The SVG may live anywhere in the document — a section figure, the abstract,
    or the title-page front matter (arXiv 2611.22299 puts its teaser figure
    there). Walking only ``doc.sections``/``FigureIR`` left those Markdown refs
    pointing at the un-rasterized ``.svg`` while the PNG sat unused on disk.
    A single visitor sweep over the whole IR tree has no such blind spot.
    """
    from arxiv2md_beta.ir.visitor import IRVisitor, walk

    class _Repoint(IRVisitor):
        def visit_image_ref(self, node: ImageRefIR) -> None:
            if node.src == old_src:
                node.src = new_src

    walk(doc, _Repoint())


@dataclass
class FinalizeContext:
    """Everything the shared finalize tail needs.

    Flag-style options (linked citations, structured export, anchors, …)
    ride along in ``params`` so a new ConvertParams flag needs no change at
    any call site; the remaining fields are the facts only the ingestion
    entry knows (ids, dirs, path-specific yml data).
    """

    params: ConvertParams
    arxiv_id: str
    paper_output_dir: Path
    paper_yml_data: dict[str, Any]
    images_subdir: str
    version: str | None = None
    extra_metadata: dict[str, Any] = field(default_factory=dict)
    include_abstract_in_tree: bool | None = None


# ── Abstract normalization (shared by all four ingestion paths) ────────


def strip_abstract_heading(doc: DocumentIR) -> None:
    """Remove the redundant ``Abstract`` label from ``doc.abstract``.

    arXiv HTML abstracts often contain ``<h6>Abstract</h6>`` which the HTML
    builder converts to a ``HeadingIR`` (dropped here), or bakes the word
    into the first paragraph's text (trimmed here). The emitter already
    renders its own ``## Abstract`` heading, so any duplicate is removed
    in-place. Shared with every ingestion path since audit6 B8 — the three
    local/LaTeX paths used to skip this and emit a doubled abstract heading.
    """
    from arxiv2md_beta.ir.blocks import HeadingIR, ParagraphIR
    from arxiv2md_beta.ir.inlines import TextIR

    if not doc.abstract:
        return
    keep: list = []
    for blk in doc.abstract:
        if isinstance(blk, HeadingIR):
            text = " ".join(il.text for il in blk.inlines if isinstance(il, TextIR)).strip().lower()
            if text == "abstract":
                continue
        keep.append(blk)

    # "Abstract This paper ..." baked into the first paragraph's first text.
    for blk in keep:
        if not isinstance(blk, ParagraphIR) or not blk.inlines:
            continue
        first = blk.inlines[0]
        if not isinstance(first, TextIR):
            break
        stripped = re.sub(r"^abstract\b[\s:.-]*", "", first.text, count=1, flags=re.I)
        if stripped != first.text:
            first.text = stripped.lstrip()
            if not first.text:
                blk.inlines.pop(0)
        break
    doc.abstract = [b for b in keep if not (isinstance(b, ParagraphIR) and not b.inlines)]


def _abstract_included(section_filter_mode: str, selected_sections: list[str]) -> bool:
    """Same decision ``IngestionOrchestrator._filter_sections`` makes (audit6 B8)."""
    abstract_key = get_settings().ingestion.abstract_section_title.lower()
    selected_lower = [s.lower() for s in selected_sections]
    if section_filter_mode == "exclude":
        return abstract_key not in selected_lower
    return not selected_lower or abstract_key in selected_lower


def normalize_abstract(doc: DocumentIR, *, section_filter_mode: str, selected_sections: list[str]) -> None:
    """Normalize the abstract for emission — identical on all four input paths.

    - strip the in-document ``Abstract`` heading (the emitter renders its own);
    - drop ``doc.abstract`` entirely when the user's section filter excludes
      the abstract;
    - drop a duplicate ``Abstract`` section from ``doc.sections`` when its
      content already lives in ``doc.abstract`` (otherwise local HTML with an
      arXiv-style abstract emitted it twice). Never drops content: a section
      carrying the only abstract copy stays.

    audit6 B8: this used to be private to the remote-HTML orchestrator, so
    ``--sections Introduction --section-filter-mode include`` still emitted
    the full abstract on the other three paths.
    """
    strip_abstract_heading(doc)
    if not _abstract_included(section_filter_mode, selected_sections):
        doc.abstract = []
    if doc.abstract:
        abstract_title = get_settings().ingestion.abstract_section_title.strip().lower()
        doc.sections = [s for s in doc.sections if s.title.strip().lower() != abstract_title]


def finalize_ingestion_output(
    doc: DocumentIR,
    ctx: FinalizeContext,
) -> tuple[IngestionResult, IngestionMetadata]:
    """Shared ingestion tail: emit Markdown, build result, write paper.yml + structured JSON.

    This is the single implementation of the finalize steps shared by every
    ingestion path (remote HTML orchestrator, LaTeX, local archive, local
    HTML). It replaces the copy-pasted variants that had drifted (e.g. the
    LaTeX paths forgot to forward ``remove_inline_citations`` /
    ``linked_citations``).

    Flag-style options (linked citations, structured export, anchors, …)
    come straight from ``ctx.params`` — adding a new ConvertParams flag no
    longer means forwarding it through every call site by hand.

    ``ctx.include_abstract_in_tree`` controls whether the ``Abstract`` line
    appears in the sections tree. ``None`` (the default) derives it from
    ``doc.metadata.abstract_text``; the HTML orchestrator passes the
    section-filter decision explicitly (an ``Abstract``-filtered conversion
    must not advertise an abstract it did not emit).

    Returns ``(IngestionResult, metadata_dict)``. paper.yml and structured
    export failures are logged and swallowed so they never abort an otherwise
    successful conversion (same policy the call sites previously had).
    """
    arxiv_id = ctx.arxiv_id
    version = ctx.version
    p = ctx.params

    reference_section_titles = get_settings().ingestion.reference_section_titles
    # audit6 B8: abstract normalization is shared, so the local-archive /
    # local-HTML / LaTeX paths behave exactly like the remote-HTML
    # orchestrator (heading strip + section-filter drop + duplicate-section
    # drop). Runs before emission and the structured export so every output
    # sees the same document.
    normalize_abstract(
        doc,
        section_filter_mode=p.section_filter_mode,
        selected_sections=collect_sections(p.sections, p.section),
    )
    content, content_references, content_appendix = emit_split_markdown(
        doc,
        reference_section_titles=reference_section_titles,
        linked_citations=p.linked_citations,
        remove_inline_citations=p.remove_inline_citations,
        include_anchors=p.include_anchors,
    )

    m = doc.metadata
    result_title = m.title or arxiv_id
    author_names = m.author_names
    summary_lines: list[str] = []
    if result_title:
        summary_lines.append(f"# Title: {result_title}")
    summary_lines.append(f"- ArXiv: {arxiv_id}")
    if version:
        summary_lines.append(f"- Version: {version}")
    if m.authors:
        # Per-author bullets with affiliations (same shape the HTML
        # orchestrator always showed — kept when the paths were unified).
        summary_lines.append("- Authors:")
        for author in m.authors:
            affils = ", ".join(author.affiliations) if author.affiliations else ""
            summary_lines.append(f"  - {author.name} — {affils}" if affils else f"  - {author.name}")
    n_sections = count_sections(cast("list[Any]", doc.sections))
    summary_lines.append(f"- Sections: {n_sections}")
    show_abstract = bool(m.abstract_text) if ctx.include_abstract_in_tree is None else ctx.include_abstract_in_tree
    tree_lines = ["Sections:"]
    if show_abstract:
        tree_lines.append("Abstract")
    tree_lines.append(create_sections_tree(cast("list[Any]", doc.sections)))
    sections_tree = "\n".join(tree_lines)
    token_body = "\n".join(x for x in (content, content_references, content_appendix or "") if x)
    token_estimate = format_token_count(sections_tree + "\n" + token_body)
    if token_estimate:
        summary_lines.append(f"- Estimated tokens: {token_estimate}")

    # Flat YAML front matter for the written paper.md — derived from the
    # same paper.yml dict so file header and metadata can never drift.
    # Best-effort: a front-matter failure must not abort the conversion.
    front_matter: str | None = None
    fm_enabled = p.md_front_matter
    if fm_enabled is None:
        fm_enabled = get_settings().output.md_front_matter
    if fm_enabled and ctx.paper_yml_data:
        try:
            from loguru import logger

            from arxiv2md_beta.output.markdown.front_matter import build_front_matter
            from arxiv2md_beta.output.metadata.paper_yml import _metadata_to_paper_yml

            paper_dict = _metadata_to_paper_yml(ctx.paper_yml_data).get("paper") or {}
            if paper_dict:
                front_matter = build_front_matter(paper_dict, sections=n_sections)
        except Exception as e:  # noqa: BLE001 - front matter is best-effort
            logger.warning(f"Failed to build front matter, omitting: {e}")

    result = IngestionResult(
        summary="\n".join(summary_lines),
        sections_tree=sections_tree,
        content=content,
        content_references=content_references,
        content_appendix=content_appendix,
        front_matter=front_matter,
    )

    # save_paper_metadata is best-effort and swallows+warns internally
    # (output/metadata.py) — no wrapper needed here.
    from arxiv2md_beta.output.metadata.paper_yml import save_paper_metadata

    save_paper_metadata(ctx.paper_yml_data, ctx.paper_output_dir)

    structured_export = run_structured_export(
        doc,
        ctx.paper_output_dir,
        mode=p.structured_output,
        emit_graph_csv=p.emit_graph_csv,
        images_subdir=ctx.images_subdir,
    )

    metadata = IngestionMetadata(
        arxiv_id=arxiv_id,
        title=result_title,
        authors=author_names,
        abstract=m.abstract_text,
        paper_output_dir=ctx.paper_output_dir,
        structured_export=structured_export,
        # Typed field, not just ``extra``: persistence reads it for the
        # manifest and the classic naming scheme.
        submission_date=ctx.extra_metadata.get("submission_date"),
        extra=ctx.extra_metadata,
    )
    return result, metadata


def run_structured_export(
    doc: DocumentIR,
    output_dir: Path,
    *,
    mode: str,
    emit_graph_csv: bool,
    images_subdir: str,
) -> dict[str, Any]:
    """Write the ``paper.*.json`` bundle for *doc* if *mode* is not ``none``.

    Returns the emitter's path mapping (empty dict when disabled). Errors are
    logged and swallowed at this layer so a structured-export failure never
    aborts an otherwise-successful conversion; callers that want fail-fast
    behavior should validate *mode* first.
    """
    from loguru import logger

    from arxiv2md_beta.ir.emitters.json_emitter import JsonEmitter, normalize_structured_mode

    sm = normalize_structured_mode(mode)
    if sm == "none":
        return {}
    try:
        return JsonEmitter(mode=sm).write_bundle(
            doc,
            output_dir,
            images_subdir=images_subdir,
            emit_graph_csv=emit_graph_csv,
        )
    except (OSError, ValueError, TypeError, RuntimeError) as e:
        logger.warning(f"Structured JSON export failed: {e}")
        return {}
