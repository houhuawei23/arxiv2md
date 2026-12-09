r"""Detect incomplete / truncated arXiv HTML renderings (LaTeXML failures).

Some arXiv HTML builds abort mid-conversion — most notably when the paper
defines custom ``tcolorbox`` / ``\newtcbox`` macros the renderer cannot handle.
The failure is silent: the downloaded ``source.html`` stops after a handful of
sections and dumps raw TeX macro definitions as visible text where the body
should be.  arxiv2md's stub quality gate only checks output *length*, so a
truncated-but-large paper converts with ``status: ok`` and a ``paper.md`` that
ends at (say) §5.1.

This module recognizes that signature **before** the Markdown is written and
produces a structured, actionable warning — including the ``--parser latex``
remedy and the ``--html-incomplete fallback`` auto-retry switch.  It is a pure
detector: nothing here raises, rewrites output, or fetches the network.

The second half inspects the *emitted* Markdown instead: LaTeXML also emits
huge raw-HTML table cells, dangling image links, leftover TeX macros and broken
inline math, all of which sail through the byte-count stub gate.  Those checks
are pure and non-fatal too — they only feed the existing logger/Summary warning
channel so a degraded ``paper.md`` can no longer masquerade as a clean result.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote

from bs4 import BeautifulSoup

from arxiv2md_beta.contracts import HtmlCompletenessIssue
from arxiv2md_beta.utils.logging_config import get_logger

if TYPE_CHECKING:
    from arxiv2md_beta.contracts import ParsedArxivHtml

logger = get_logger()

# TeX commands that almost never appear as *visible prose* in a successfully
# rendered paper.  LaTeXML leaks them verbatim into the body when it bails out
# on the corresponding package (tcolorbox, colortbl, amsthm, ...).
_HIGH_SIGNAL_MACROS = frozenset(
    {
        "newtcbox",
        "newtcolorbox",
        "tcolorboxenvironment",
        "newcolumntype",
        "definecolor",
        "colorlet",
        "newtheorem",
        "newenvironment",
        "declaremathoperator",
        "makeatletter",
        "makeatother",
        "nobarriersection",
        "restorebarrier",
    }
)
# Generic definitions are benign in isolation (papers show code snippets), but
# a cluster of them in visible text is another strong truncation signal.
_GENERIC_MACROS = frozenset(
    {"newcommand", "renewcommand", "providecommand", "def", "newlength", "newcounter", "newsavebox"}
)

_RAW_TEX_RE = re.compile(r"\\([A-Za-z@]{2,})")
_SKIP_TAGS = frozenset({"script", "style", "code", "pre", "math", "svg", "textarea"})


def _visible_text_chunks(soup: BeautifulSoup) -> list[str]:
    """Return visible text nodes, excluding code/math/script and their kin.

    Non-mutating (unlike ``decompose()``) so callers can keep using the same
    soup for title/author/abstract extraction.
    """
    chunks: list[str] = []
    for node in soup.find_all(string=True):
        parent = node.parent
        if parent is None:
            continue
        chain = {parent.name}
        chain.update(ancestor.name for ancestor in parent.parents if getattr(ancestor, "name", None))
        if chain & _SKIP_TAGS:
            continue
        text = str(node).strip()
        if text:
            chunks.append(text)
    return chunks


def detect_html_completeness(
    document: BeautifulSoup | str,
    parsed: ParsedArxivHtml | None = None,
) -> HtmlCompletenessIssue | None:
    """Detect a truncated LaTeXML rendering from its leaked raw-TeX signature.

    Parameters:
        document: Parsed soup or raw HTML string.  Passing an already-built
            soup avoids a second BeautifulSoup parse in the hot path.
        parsed: Optional :class:`ParsedArxivHtml` used for the authoritative
            section count / last-section title (cheaper than re-scanning).

    Returns:
        An :class:`HtmlCompletenessIssue` when the signature is present, else
        ``None``.  Pure detection — never raises on malformed HTML.
    """
    soup = document if isinstance(document, BeautifulSoup) else BeautifulSoup(document, "html.parser")

    chunks = _visible_text_chunks(soup)
    text = " ".join(chunks)
    commands = set(_RAW_TEX_RE.findall(text))

    high_hits = sorted(commands & _HIGH_SIGNAL_MACROS)
    generic_hits = sorted(commands & _GENERIC_MACROS)

    if parsed is not None:
        section_count = len(parsed.sections)
        last_section = parsed.sections[-1].title if parsed.sections else None
    else:
        section_nodes = soup.find_all("section", class_=re.compile(r"ltx_section"))
        section_count = len(section_nodes)
        last_section = None
        if section_nodes:
            heading = section_nodes[-1].find(["h1", "h2", "h3"], class_=re.compile(r"ltx_title"))
            last_section = heading.get_text(" ", strip=True) if heading else None

    signals: list[str] = []
    if high_hits:
        signals.append("raw_tex_macro_dump:" + ",".join(high_hits))
    if len(high_hits) + len(generic_hits) >= 3:
        signals.append("many_raw_tex_commands")
    # Count alone is harmless (many short papers have ~5 sections); only treat
    # it as corroborating evidence when raw TeX leaked into the body.
    if section_count and section_count <= 6 and (high_hits or generic_hits):
        signals.append(f"very_few_sections:{section_count}")
    if not signals:
        return None

    # Prefer a chunk carrying an unmistakable macro leak; a generic heading
    # like ``\texorpdfstring`` would be a less useful diagnostic sample.
    macro_sample = next(
        (chunk for chunk in chunks if any("\\" + macro in chunk for macro in high_hits)),
        None,
    )
    if macro_sample is None:
        macro_sample = next((chunk for chunk in chunks if "\\" in chunk), None)
    return HtmlCompletenessIssue(
        signals=tuple(signals),
        section_count=section_count,
        last_section=last_section,
        macro_sample=macro_sample,
        confidence="high" if high_hits else "medium",
    )


def format_completeness_warning(arxiv_id: str, issue: HtmlCompletenessIssue) -> str:
    """Build the user-facing warning, including the concrete LaTeX remedy."""
    lines = [
        f"[{arxiv_id}] POSSIBLE INCOMPLETE HTML RENDERING (confidence: {issue.confidence}).",
        f"  signals      : {', '.join(issue.signals)}",
        f"  sections     : {issue.section_count}",
    ]
    if issue.last_section:
        lines.append(f"  last section : {issue.last_section}")
    if issue.macro_sample:
        sample = issue.macro_sample[:160].replace("\n", " ")
        lines.append(f"  raw TeX leak : {sample!r}")
    lines.extend(
        [
            "  arXiv's LaTeXML renderer likely aborted (often custom tcolorbox/\\newtcbox macros).",
            "  The truncated HTML converts to a deceptively 'ok' paper.md that stops early.",
            "  RECOMMENDED: re-convert from the TeX source instead:",
            f"      arxiv2md-beta convert {arxiv_id} --parser latex",
            "  Or auto-retry on detection: pass --html-incomplete fallback",
            "  (modes: warn = default, fallback = auto-switch to LaTeX, ignore = silent).",
        ]
    )
    return "\n".join(lines)


def report_completeness_issue(
    issue: HtmlCompletenessIssue | None,
    arxiv_id: str,
    policy: str,
) -> str | None:
    """Apply the ``--html-incomplete`` policy and return the warning text.

    ``"ignore"`` stays silent; ``"warn"`` / ``"fallback"`` log a prominent
    warning and return its text so callers can attach it to the result summary.
    """
    if issue is None or policy == "ignore":
        return None
    warning = format_completeness_warning(arxiv_id, issue)
    logger.warning(warning)
    return warning


# ─────────────────────────────────────────────────────────────────────────────
# Product-side structural health checks
#
# The detector above reads the HTML *source*; everything below reads the
# Markdown *product* after emission.  Both families answer the same user
# question — "did conversion really succeed?" — so they share this module and
# the same non-fatal warning channel, but they look for disjoint signatures
# (source truncation vs. structural degeneration in the written file).
# ─────────────────────────────────────────────────────────────────────────────

# ar5iv/LaTeXML wraps complex table cells (checkboxes, nested math) in these
# classes and embeds MathML inside; whole tables also arrive as raw
# ``<table class="ltx_tabular ...">``. Emitting the original HTML is deliberate
# — flattening it would lose information — so we warn instead of rewriting.
_RAW_TABLE_CELL_RE = re.compile(r"ltx_inline-block|ltx_markedasmath|ltx_tabular")

# Markdown image target, with an optional quoted title. Remote/data/anchor
# targets are never checked against the local filesystem.
_IMAGE_LINK_RE = re.compile(r'!\[[^\]]*\]\(([^)\s]+)(?:\s+"[^"]*")?\)')
_NON_LOCAL_TARGET_RE = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|#|//)", re.IGNORECASE)

# ``newtcbox`` / ``definecolor`` are already reported by
# :func:`detect_html_completeness` via ``_HIGH_SIGNAL_MACROS``. Only list the
# residual macros that detector does NOT cover, so a single paper cannot
# produce a duplicate pair of warnings for the same leaked command.
_RESIDUAL_TEX_MACROS = ("cref", "corremail", "usepackage", "documentclass")
_RESIDUAL_TEX_MACRO_RE = re.compile(r"\\(" + "|".join(_RESIDUAL_TEX_MACROS) + r")\b")

_BROKEN_MATH_RE = re.compile(r"\$\\?<br\s*/?>\s*\$")
# A heading glued to preceding text (``...text### 3.1 Method``) is the v0.15.1
# cross-block dollar-compression signature. The lookbehind requires a real
# non-#/non-space character *before* the hashes: plain ``\S`` would eat the
# first ``#`` of a legitimate ``### Sub`` line and flag every heading (audit:
# 36/36 Multi-Agent papers were falsely flagged).
_INLINE_HEADING_RE = re.compile(r"(?<=[^#\s])#{2,}\s")
# Structural HTML tags that have no reason to appear in converted prose. The
# multi-image grid intentionally emits <table>/<img> HTML, so those are not
# listed. A leaked <dl>/<div>/<svg>/... is a builder fallback, i.e. content
# that was not converted at all.
_RAW_HTML_BLOCK_RE = re.compile(
    r"</?(?:div|span|dl|dt|dd|svg|figure|section|li|ul|ol|nav|aside|details|form|object)\b",
    re.IGNORECASE,
)
_LONG_LINE_CHARS = 2000
_MAX_DETAILS = 3


@dataclass(frozen=True)
class MarkdownStructureIssue:
    """One structural finding in the emitted Markdown.

    Attributes:
        kind: Stable machine-readable tag (``raw_html_table_cell``,
            ``missing_image``, ``raw_tex_macro``, ``long_pipe_line``,
            ``inline_heading``, ``broken_math``).
        detail: Short human-readable evidence (paths, line numbers, samples).
    """

    kind: str
    detail: str


def _prose_lines(markdown: str) -> list[tuple[int, str]]:
    r"""Return ``(line number, line)`` pairs outside fenced code blocks.

    A paper may legitimately show TeX source in a fenced block; skipping those
    lines prevents a code sample containing ``\\usepackage`` from being mistaken
    for a leaked macro. Non-mutating and tolerant of unclosed fences.
    """
    lines: list[tuple[int, str]] = []
    in_fence = False
    fence_marker = ""
    for lineno, line in enumerate(markdown.splitlines(), start=1):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            if not in_fence:
                in_fence, fence_marker = True, marker
            elif marker == fence_marker:
                in_fence = False
            continue
        if not in_fence:
            lines.append((lineno, line))
    return lines


def detect_markdown_structure_issues(
    markdown: str,
    *,
    base_dir: Path | None = None,
) -> list[MarkdownStructureIssue]:
    """Detect structural degeneration in a converted paper's Markdown.

    Parameters:
        markdown: The text actually written to ``paper.md`` (body is enough;
            the front-matter/summary prefix carries no tables or images).
        base_dir: Directory the Markdown lives in; relative image targets are
            resolved against it. ``None`` disables the image-existence check.

    Returns:
        A list of findings (possibly empty). Pure detection: never raises on
        malformed Markdown, never rewrites the text, never touches the network.
    """
    issues: list[MarkdownStructureIssue] = []
    if not markdown:
        return issues

    lines = _prose_lines(markdown)
    prose = "\n".join(line for _, line in lines)

    # 1. Complex LaTeXML table cells left as raw HTML/MathML.
    raw_hits = len(_RAW_TABLE_CELL_RE.findall(prose))
    if raw_hits:
        issues.append(
            MarkdownStructureIssue(
                "raw_html_table_cell",
                f"{raw_hits} occurrence(s) of ltx_inline-block/ltx_markedasmath",
            )
        )

    # 2. Dangling local image links (including missing SVG figure targets).
    if base_dir is not None:
        missing: list[str] = []
        seen: set[str] = set()
        for raw_target in _IMAGE_LINK_RE.findall(prose):
            target = raw_target.strip().strip("<>")
            if not target or _NON_LOCAL_TARGET_RE.match(target):
                continue
            relative = unquote(target.split("#", 1)[0].split("?", 1)[0].strip())
            if not relative or relative in seen:
                continue
            seen.add(relative)
            if not (base_dir / relative).is_file():
                missing.append(relative)
        if missing:
            shown = ", ".join(missing[:_MAX_DETAILS])
            extra = len(missing) - _MAX_DETAILS
            if extra > 0:
                shown += f" (+{extra} more)"
            issues.append(MarkdownStructureIssue("missing_image", shown))

    # 3. Residual TeX macros not already covered by the truncation detector.
    macros = sorted(set(_RESIDUAL_TEX_MACRO_RE.findall(prose)))
    if macros:
        issues.append(MarkdownStructureIssue("raw_tex_macro", ", ".join("\\" + m for m in macros)))

    # 4. v0.15.1 line-compression signature: giant pipe lines and inline heads.
    long_lines = [(n, len(line)) for n, line in lines if len(line) > _LONG_LINE_CHARS and "|" in line]
    if long_lines:
        shown = ", ".join(f"L{n} ({size} chars)" for n, size in long_lines[:_MAX_DETAILS])
        extra = len(long_lines) - _MAX_DETAILS
        if extra > 0:
            shown += f" (+{extra} more lines)"
        issues.append(MarkdownStructureIssue("long_pipe_line", shown))

    inline_heads = [n for n, line in lines if _INLINE_HEADING_RE.search(line)]
    if inline_heads:
        shown = ", ".join(f"L{n}" for n in inline_heads[:_MAX_DETAILS])
        extra = len(inline_heads) - _MAX_DETAILS
        if extra > 0:
            shown += f" (+{extra} more lines)"
        issues.append(MarkdownStructureIssue("inline_heading", shown))

    # 5. Broken inline math such as ``$\<br>$``.
    broken = [n for n, line in lines if _BROKEN_MATH_RE.search(line)]
    if broken:
        shown = ", ".join(f"L{n}" for n in broken[:_MAX_DETAILS])
        extra = len(broken) - _MAX_DETAILS
        if extra > 0:
            shown += f" (+{extra} more lines)"
        issues.append(MarkdownStructureIssue("broken_math", shown))

    # 6. Leaked structural HTML (builder fell back to RawBlock/RawInline).
    # Skip when raw table markup was already reported: the same leaked blocks
    # would otherwise produce two warnings for one problem.
    if not raw_hits:
        raw_html = len(_RAW_HTML_BLOCK_RE.findall(prose))
        if raw_html:
            issues.append(MarkdownStructureIssue("raw_html_block", f"{raw_html} raw HTML tag(s)"))

    return issues


_STRUCTURE_ADVICE = {
    "raw_html_table_cell": (
        "Raw LaTeXML table markup leaked into Markdown "
        "(ltx_inline-block / ltx_markedasmath / ltx_tabular). "
        "If the table carries conclusions, re-convert from the PDF with mineru."
    ),
    "missing_image": "Local image target(s) referenced by the Markdown do not exist:",
    "raw_tex_macro": "Unresolved TeX macro(s) leaked into the Markdown:",
    "long_pipe_line": "Suspected stale v0.15.1 output (table collapsed into one line):",
    "inline_heading": "Suspected stale v0.15.1 output (heading glued to preceding text):",
    "broken_math": r"Broken inline math (e.g. $\<br>$):",
    "raw_html_block": "Structural HTML leaked into the Markdown (unconverted block):",
}


def format_structure_warning(arxiv_id: str, issue: MarkdownStructureIssue) -> str:
    """Render one finding as an actionable, non-fatal warning."""
    advice = _STRUCTURE_ADVICE.get(issue.kind, "Markdown structure anomaly:")
    lines = [
        f"[{arxiv_id}] MARKDOWN STRUCTURE WARNING ({issue.kind}).",
        f"  {advice}",
        f"  detail   : {issue.detail[:240]}",
    ]
    if issue.kind in {"long_pipe_line", "inline_heading"}:
        lines.append("  RECOMMENDED: re-convert with the current version, e.g. arxiv2md-beta convert <id> --force")
    return "\n".join(lines)


def report_structure_issues(
    issues: Sequence[MarkdownStructureIssue],
    arxiv_id: str,
) -> list[str]:
    """Log findings and return their Summary text.

    Mirrors :func:`report_completeness_issue`: warnings are always non-fatal,
    so callers can attach the returned strings to ``IngestionResult.warnings``
    without changing the exit code.
    """
    warnings: list[str] = []
    for issue in issues:
        warning = format_structure_warning(arxiv_id, issue)
        logger.warning(warning)
        warnings.append(warning)
    return warnings
