"""Shared DocumentIR build steps for the local-archive and local-HTML paths.

The four input paths build the same IR with the same pass pipeline; only the
builder and the image resolver inputs differ. These helpers replace the
copy-pasted ``_build_ir`` closures that previously drifted between the
remote and local implementations. They also host the shared *middle* of the
LaTeX and local-HTML flows (image processing + label map + include
resolution + IR build), which the remote-LaTeX and local-archive entry
points supply only with different metadata sources (audit batch C1).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from arxiv2md_beta.contracts import TexSourceInfo
from arxiv2md_beta.exceptions import ParserNotAvailableError
from arxiv2md_beta.images.processor import (
    build_latex_image_label_map,
    process_images_async,
)
from arxiv2md_beta.ingestion.finalize.finalize import persist_inline_svgs
from arxiv2md_beta.ir import HTMLBuilder, LaTeXBuilder
from arxiv2md_beta.ir.document import DocumentIR
from arxiv2md_beta.ir.resolvers import ImageResolver
from arxiv2md_beta.ir.transforms import build_default_pipeline
from arxiv2md_beta.params import ConvertParams
from arxiv2md_beta.settings import get_settings


def _default_pipeline(
    parser: Literal["html", "latex"],
    section_filter_mode: str,
    sections: list[str],
    remove_refs: bool,
):
    return build_default_pipeline(
        parser=parser,
        section_filter_mode=section_filter_mode,
        selected_sections=sections or [],
        remove_refs=remove_refs,
        reference_section_titles=get_settings().ingestion.reference_section_titles,
    )


def populate_assets(doc: DocumentIR, image_resolver: ImageResolver, paper_output_dir: Path) -> None:
    """Record every resolved image on ``doc.assets`` for ``paper.assets.json``.

    audit6 B4: this used to run only on the remote-HTML path, so the local
    archive / local HTML / LaTeX paths listed only the builder's inline SVGs
    in ``paper.assets.json`` while every raster image went missing. Must run
    before the transform pipeline / emitters (the ordering the remote-HTML
    path always used).
    """
    from arxiv2md_beta.ir.assets import ImageAsset, SvgAsset

    seen_paths: set[str] = set()
    for key, path in image_resolver.iter_assets():
        try:
            rel = str(path.relative_to(paper_output_dir))
        except ValueError:
            rel = path.as_posix()
        if rel in seen_paths:
            continue
        seen_paths.add(rel)
        ext = path.suffix.lower()
        asset_cls = SvgAsset if ext == ".svg" else ImageAsset
        if isinstance(key, int):
            doc.assets.append(asset_cls(path=rel, figure_index=key))
        else:
            doc.assets.append(asset_cls(path=rel, tex_stem=key))


def build_html_document(
    parsed: object,
    *,
    arxiv_id: str,
    image_stem_map: dict[str, Path],
    images_subdir: str,
    section_filter_mode: str,
    sections: list[str] | None,
    remove_refs: bool,
    paper_output_dir: Path,
) -> DocumentIR:
    """Parse already-extracted arXiv HTML into a transformed ``DocumentIR``."""
    image_resolver = ImageResolver(stem_map=image_stem_map)
    doc = HTMLBuilder(
        image_resolver=image_resolver,
        images_subdir=images_subdir,
    ).build(parsed, arxiv_id=arxiv_id)
    populate_assets(doc, image_resolver, paper_output_dir)
    _default_pipeline("html", section_filter_mode, sections or [], remove_refs).run(doc)
    persist_inline_svgs(doc, paper_output_dir)
    return doc


def build_latex_document(
    tex_content: str,
    *,
    arxiv_id: str,
    image_path_map: dict[str, Path],
    base_dir: Path,
    title: str | None,
    authors: list[str] | None,
    abstract: str | None,
    images_subdir: str,
    section_filter_mode: str,
    sections: list[str] | None,
    remove_refs: bool,
    paper_output_dir: Path,
) -> DocumentIR:
    """Parse resolved LaTeX source into a transformed ``DocumentIR``."""
    image_resolver = ImageResolver(path_map=image_path_map)
    doc = LaTeXBuilder(image_resolver=image_resolver).build(
        tex_content,
        arxiv_id=arxiv_id,
        title=title,
        authors=authors,
        abstract=abstract,
        base_dir=base_dir,
        images_subdir=images_subdir,
    )
    populate_assets(doc, image_resolver, paper_output_dir)
    _default_pipeline("latex", section_filter_mode, sections or [], remove_refs).run(doc)
    return doc


# ── Shared flow middles (audit batch C1) ────────────────────────────────


async def build_latex_from_tex_source(
    tex_source_info: TexSourceInfo,
    *,
    params: ConvertParams,
    arxiv_id: str,
    title: str | None,
    authors: list[str] | None,
    abstract: str | None,
    images_dir_name: str,
    sections: list[str],
    paper_output_dir: Path,
    parse_error: Callable[[Exception], Exception],
) -> DocumentIR:
    """Shared middle of the two LaTeX flows (remote and local archive).

    Image processing → label map → include resolution → ``build_latex_document``,
    with the blocking pandoc call offloaded to a thread. ``ParserNotAvailableError``
    passes through untouched; every other build failure is re-raised via
    *parse_error* so each entry point keeps its own exception type
    (``ParseError`` remote, ``LocalIngestionError`` local archive).
    """
    # Process images if enabled
    processed_images = None
    if not params.no_images:
        processed_images = await process_images_async(
            tex_source_info,
            paper_output_dir,
            images_dir_name,
            disable_tqdm=params.no_progress or None,
            max_concurrency=params.concurrency,
        )

    # Build image map from LaTeX labels/paths to local paths
    latex_image_map = build_latex_image_label_map(tex_source_info, processed_images)

    def _build_ir() -> DocumentIR:
        from arxiv2md_beta.sources.latex.includes import resolve_latex_includes

        main_tex = tex_source_info.main_tex_file
        assert main_tex is not None
        tex_content = resolve_latex_includes(main_tex, tex_source_info.extracted_dir)
        return build_latex_document(
            tex_content,
            arxiv_id=arxiv_id,
            image_path_map=latex_image_map,
            base_dir=tex_source_info.extracted_dir,
            title=title,
            authors=authors,
            abstract=abstract,
            images_subdir=images_dir_name,
            section_filter_mode=params.section_filter_mode,
            sections=sections,
            remove_refs=params.remove_refs,
            paper_output_dir=paper_output_dir,
        )

    try:
        return await asyncio.to_thread(_build_ir)
    except ParserNotAvailableError:
        raise
    except Exception as e:
        raise parse_error(e) from e


def build_image_stem_map(images_dir: Path, images_subdir: str) -> dict[str, Path]:
    """Map each copied image's name and stem to its paper-relative path.

    E.g. ``<paper_output_dir>/<images_subdir>/foo.png`` → both ``foo.png`` and
    ``foo`` resolve to ``<images_subdir>/foo.png``.
    """
    image_stem_map: dict[str, Path] = {}
    for img in images_dir.iterdir():
        if img.is_file():
            rel = Path(images_subdir) / img.name
            image_stem_map[img.name] = rel
            image_stem_map[img.stem] = rel
    return image_stem_map


async def build_local_html_document(
    parsed: object,
    *,
    params: ConvertParams,
    arxiv_id: str,
    sections: list[str],
    paper_output_dir: Path,
    images_dir_name: str,
    image_sources_dir: Path | None,
    build_error: Callable[[Exception], Exception],
    log_copied: bool = False,
) -> DocumentIR:
    """Shared middle of the two local-HTML flows (archive and single file).

    Creates ``<paper_output_dir>/<images_dir_name>``, copies the image assets
    from *image_sources_dir* (``None`` = nothing to copy) off the event loop,
    derives the stem→path resolver from what was copied, then runs the shared
    ``build_html_document`` step. Build failures are re-raised via
    *build_error* so each entry point keeps its own exception type.
    """
    images_dir = paper_output_dir / images_dir_name
    images_dir.mkdir(parents=True, exist_ok=True)

    # Copy images from the source tree to the output directory (bulk copies
    # are IO-bound: off the loop, audit5 X9)
    copied = 0
    if not params.no_images and image_sources_dir is not None:
        from arxiv2md_beta.ingestion.build.files import collect_image_sources, copy_images_into

        copied = await asyncio.to_thread(copy_images_into, collect_image_sources(image_sources_dir), images_dir)
    if log_copied and copied > 0:
        from arxiv2md_beta.utils.logging_config import get_logger

        get_logger().info(f"Copied {copied} associated file(s) from {image_sources_dir}")

    # Build an image resolver from the copied files
    image_stem_map = build_image_stem_map(images_dir, images_dir_name)

    try:
        return await asyncio.to_thread(
            build_html_document,
            parsed,
            arxiv_id=arxiv_id,
            image_stem_map=image_stem_map,
            images_subdir=images_dir_name,
            section_filter_mode=params.section_filter_mode,
            sections=sections,
            remove_refs=params.remove_refs,
            paper_output_dir=paper_output_dir,
        )
    except Exception as e:
        raise build_error(e) from e
