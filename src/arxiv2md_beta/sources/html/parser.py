"""Parse arXiv HTML into metadata and section structure."""

from __future__ import annotations

import copy
import re
from collections.abc import Iterable
from datetime import datetime
from difflib import SequenceMatcher

from arxiv2md_beta.contracts import ParsedArxivHtml, SectionNode
from arxiv2md_beta.sources.html.authors import _extract_authors_with_affiliations
from arxiv2md_beta.sources.html.completeness import detect_html_completeness
from arxiv2md_beta.sources.html.degraded import (
    _extract_degraded_title,
    _find_degraded_abstract_para,
    _find_document_root,
)
from arxiv2md_beta.utils.html_attrs import attr_optional
from arxiv2md_beta.utils.html_attrs import classes as css_classes

try:
    from bs4 import BeautifulSoup
    from bs4.element import NavigableString, Tag
except ImportError as exc:  # pragma: no cover - runtime dependency check
    from arxiv2md_beta.exceptions import UserInputError

    raise UserInputError("BeautifulSoup4 is required for HTML parsing (pip install beautifulsoup4).") from exc


_HEADING_RE = re.compile(r"^h[1-6]$")
# <title> fallback must not swallow figure/table captions (LaTeXML puts the
# first caption there when \title is not recognized).
_CAPTION_RE = re.compile(r"^(?:figure|table|listing)\s+\d+", re.I)


def _find_abstract_div(soup: BeautifulSoup) -> Tag | None:
    """Return the *populated* ``.ltx_abstract`` div, not just the first one.

    LaTeXML sometimes emits an empty ``abstract1`` (heading only) followed by
    the real ``abstract2`` carrying the body — arXiv 2611.23068 is one such
    paper. ``soup.find`` on the class returned the empty div and silently
    dropped the whole abstract, so all abstract consumers share this selector.
    """
    candidates = [t for t in soup.find_all(class_=re.compile(r"ltx_abstract")) if isinstance(t, Tag)]
    if not candidates:
        return None
    for div in candidates:
        text = re.sub(r"^abstract\b[\s:.-]*", "", div.get_text(" ", strip=True), count=1, flags=re.I)
        if text.strip():
            return div
    return candidates[0]


def _extract_front_matter_html(soup: BeautifulSoup, document_root: Tag) -> str | None:
    """Extract HTML before the first section (e.g. title-block figures).

    The abstract normally anchors the scan, but degraded LaTeXML builds take
    the "poster" route: the abstract lives inside a title-page SVG and there
    is no ``.ltx_abstract`` at all (arXiv 2609.06396). In that case anchor at
    the document root and keep only figure/picture paragraphs — arbitrary
    title/author paragraphs must not be duplicated into the output.
    """
    # Anchor at the *earliest* abstract tag so title-page figures placed
    # between an empty abstract1 and a populated abstract2 are not skipped;
    # abstract *content* still comes from the populated div.
    first_abstract = soup.find(class_=re.compile(r"ltx_abstract"))
    anchor = first_abstract or _find_degraded_abstract_para(document_root)
    first_section = document_root.find("section", class_=re.compile(r"ltx_section"))
    if not first_section:
        return None
    siblings = anchor.find_next_siblings() if anchor is not None else document_root.children
    parts: list[str] = []
    for sib in siblings:
        if not isinstance(sib, Tag):
            continue
        # ``first_section`` need not be a direct child of the root (degraded
        # builds wrap sections in a div); identity/parent checks stop the scan
        # in both shapes instead of swallowing the whole article.
        if sib is first_section or sib.name == "section" or first_section in sib.descendants:
            break
        classes = css_classes(sib)
        picture_para = any(
            "ltx_picture" in (svg.get("class") or []) and svg.find_parent("svg") is None for svg in sib.find_all("svg")
        )
        if first_abstract is not None:
            # Normal papers keep the original permissive front-matter scan.
            if "ltx_figure" in str(sib) or "ltx_logical-block" in classes or "ltx_para" in classes:
                parts.append(str(sib))
        elif (sib.name == "figure" and "ltx_figure" in classes) or "ltx_logical-block" in classes:
            parts.append(str(sib))
        elif "ltx_para" in classes and picture_para:
            # No abstract anchor: only picture paragraphs, never title/authors.
            parts.append(str(sib))
    return "\n".join(parts) if parts else None


def parse_arxiv_html(html: str) -> ParsedArxivHtml:
    """Extract title, authors, abstract, and section tree from HTML."""
    soup = BeautifulSoup(html, "html.parser")
    document_root = _find_document_root(soup)

    title = _extract_title(soup, document_root)
    authors = _extract_authors_with_affiliations(soup)
    abstract = _extract_abstract(soup)
    abstract_html = _extract_abstract_html(soup)
    front_matter_html = _extract_front_matter_html(soup, document_root)
    sections = _extract_sections(document_root)
    submission_date = _extract_submission_date(soup)

    # Detect the silent LaTeXML truncation signature (leaked raw TeX macros)
    # before the document ever reaches the stub quality gate. Pure detection —
    # it never rewrites the soup, so all extractions above remain authoritative.
    parsed = ParsedArxivHtml(
        title=title,
        authors=authors,
        abstract=abstract,
        abstract_html=abstract_html,
        front_matter_html=front_matter_html,
        sections=sections,
        submission_date=submission_date,
    )
    parsed.completeness_issue = detect_html_completeness(soup, parsed)
    return parsed


def _extract_title(soup: BeautifulSoup, document_root: Tag | None = None) -> str | None:
    # Try h1.ltx_title first (ar5iv HTML)
    title_tag = soup.find("h1", class_=re.compile(r"ltx_title"))
    if title_tag:
        # LaTeXML inlines \thanks{...} notes into the title as
        # <span class="ltx_pubnotes"> (e.g. "Thanks: equal contribution");
        # drop them from a copy so the soup used for section parsing is intact.
        title_tag = copy.copy(title_tag)
        for pubnotes in title_tag.find_all(class_="ltx_pubnotes"):  # type: ignore[union-attr]
            pubnotes.decompose()
        # Filter out document type markers like [cs/0309048] Contents
        text = title_tag.get_text(" ", strip=True)
        # Remove arXiv ID patterns like [cs/0309048] or [math.AG/0211234]
        text = re.sub(r"^\s*\[[^\]]+\]\s*", "", text)
        # Remove "Contents" suffix if it's just a TOC page
        text = re.sub(r"\bContents\s*$", "", text).strip()
        if text:
            return text
    # Try other common title selectors
    for selector in ["h1.title", "h1.paper-title", "meta[property='og:title']"]:
        tag = soup.select_one(selector)
        if tag:
            text = attr_optional(tag, "content") if tag.name == "meta" else tag.get_text(" ", strip=True)  # type: ignore[assignment]
            text = re.sub(r"^\s*\[[^\]]+\]\s*", "", text)
            text = re.sub(r"\bContents\s*$", "", text).strip()
            if text:
                return text
    # Degraded LaTeXML output (style-violating TeX): \title renders as a plain
    # bold paragraph before the first section instead of h1.ltx_title.
    degraded = _extract_degraded_title(document_root or _find_document_root(soup))
    if degraded:
        return degraded
    # Fallback: try <title> but filter out site names
    if soup.title:
        text = soup.title.get_text(" ", strip=True)
        # Filter out common site title patterns
        text = re.sub(r"\s*[\|\-–—]\s*arXiv.*$", "", text, flags=re.I)
        text = re.sub(r"^\s*\[[^\]]+\]\s*", "", text)
        text = re.sub(r"\bContents\s*$", "", text).strip()
        if _CAPTION_RE.match(text):
            return None
        if text and _title_matches_a_caption(soup, text):
            return None
        if text and text.lower() not in ("arxiv", "", "contents"):
            return text
    return None


def _title_matches_a_caption(soup: BeautifulSoup, text: str) -> bool:
    r"""True when *text* is (near-)identical to a figure/table caption.

    When ``\\title`` never renders, LaTeXML puts the first caption in
    ``<title>`` — often with the ``Figure N`` tag only partially stripped
    (``"1MetaRSI-v1 at a glance..."``), so the strict ``_CAPTION_RE`` prefix
    check misses it. Compare against every caption instead; the leaked text
    is otherwise character-identical to the caption body.
    """
    normalized = re.sub(r"\s+", " ", text).strip().lower()
    if not normalized:
        return False
    for caption in soup.find_all(["figcaption"]):
        caption_text = re.sub(r"\s+", " ", caption.get_text(" ", strip=True)).strip().lower()
        if not caption_text:
            continue
        if SequenceMatcher(None, normalized, caption_text).ratio() >= 0.75:
            return True
    return False


def _extract_abstract(soup: BeautifulSoup) -> str | None:
    abstract = _find_abstract_div(soup)
    if not abstract:
        # Degraded LaTeXML output: the abstract is a plain long paragraph
        # before the first section.
        degraded = _find_degraded_abstract_para(_find_document_root(soup))
        if degraded is not None:
            text = re.sub(r"\s+", " ", degraded.get_text(" ", strip=True)).strip()
            return re.sub(r"^abstract\b[\s:.-]*", "", text, count=1, flags=re.I) or None
        return None
    text = abstract.get_text(" ", strip=True)
    # Drop the "Abstract" heading the div carries — the stored metadata and
    # the rendered "## Abstract" would otherwise both say it.
    return re.sub(r"^abstract\b[\s:.-]*", "", text, count=1, flags=re.I) or None


def _extract_abstract_html(soup: BeautifulSoup) -> str | None:
    """Extract the abstract div's inner HTML for conversion to markdown with figures.

    Returns the HTML content of the abstract div (excluding the div itself),
    or None if no abstract found. This allows processing figures inside the abstract.
    """
    abstract = _find_abstract_div(soup)
    if not abstract:
        degraded = _find_degraded_abstract_para(_find_document_root(soup))
        if degraded is None:
            return None
        inner = "".join(str(c) for c in degraded.children)  # type: ignore
        return inner.strip() if inner.strip() else None
    inner = "".join(str(c) for c in abstract.children)  # type: ignore
    return inner.strip() if inner.strip() else None


def _extract_submission_date(soup: BeautifulSoup) -> str | None:
    """Extract submission date from arXiv HTML.

    Returns date in YYYYMMDD format, or None if not found.
    """
    # Try to find date in various formats
    # Look for date patterns in the HTML
    date_patterns = [
        # Look for meta tags with date
        (lambda s: s.find("meta", attrs={"name": "citation_date"}), lambda tag: attr_optional(tag, "content")),
        # Look for date in header/footer
        (
            lambda s: s.find(class_=re.compile(r"ltx_date|arxiv-date|submission-date")),
            lambda tag: tag.get_text(),
        ),
        # Look for date in title area
        (lambda s: s.find("time"), lambda tag: tag.get("datetime") or tag.get_text()),
    ]

    for finder, extractor in date_patterns:
        try:
            element = finder(soup)
            if element:
                date_str = extractor(element)
                if date_str:
                    # Try to parse and format as YYYYMMDD
                    parsed_date = _parse_date_string(date_str)
                    if parsed_date:
                        return parsed_date
        except Exception:
            continue

    # Fallback: try to extract from arXiv ID pattern in URL or metadata
    # This is less reliable but sometimes works
    return None


def _parse_date_string(date_str: str) -> str | None:
    """Parse various date formats and return YYYYMMDD."""
    # Try common date formats
    formats = [
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d %B %Y",
        "%B %d, %Y",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%SZ",
    ]

    # Clean the string
    date_str = date_str.strip()

    # Try to extract YYYY-MM-DD pattern
    match = re.search(r"(\d{4})[-\/](\d{1,2})[-\/](\d{1,2})", date_str)
    if match:
        year, month, day = match.groups()
        return f"{year}{month.zfill(2)}{day.zfill(2)}"

    # Try parsing with datetime
    for fmt in formats:
        try:
            dt = datetime.strptime(date_str, fmt)
            return dt.strftime("%Y%m%d")
        except ValueError:
            continue

    return None


def _heading_title_text(heading: Tag) -> str:
    r"""Section-title text with ``<math>`` rendered as inline LaTeX.

    A bare ``get_text()`` would concatenate the MathML unicode glyph and the
    ``application/x-tex`` annotation (``𝒙 \bm{x}``). Instead swap each
    ``<math>`` for its LaTeX annotation wrapped in ``$...$`` so heading math
    matches inline math in the body (``$\bm{x}$``). Re-parsing the clone
    (rather than iterating children) preserves the source whitespace between
    nodes, e.g. ``<span class="ltx_tag">3 </span>On Prediction`` still yields
    ``3 On Prediction``.
    """
    clone = BeautifulSoup(str(heading), "html.parser")
    for math in clone.find_all("math"):
        annotation = math.find("annotation", attrs={"encoding": "application/x-tex"})
        latex = annotation.text.strip() if annotation and annotation.text else ""
        math.replace_with(f"${latex}$" if latex else "")
    for annotation in clone.find_all("annotation"):
        annotation.decompose()
    # Empty separator preserves the source's own whitespace (e.g. a trailing
    # space after a section-number tag) without injecting spaces where the
    # original glued elements together (``\bm{x}-prediction``).
    return re.sub(r"\s+", " ", clone.get_text("", strip=False)).strip()


def _extract_sections(root: Tag) -> list[SectionNode]:
    headings = [heading for heading in _iter_headings(root) if not _is_title_heading(heading)]
    sections: list[SectionNode] = []
    stack: list[SectionNode] = []

    for heading in headings:
        level = int(heading.name[1])
        title = _heading_title_text(heading)
        anchor = attr_optional(heading, "id")
        if not anchor and isinstance(heading.parent, Tag):
            anchor = attr_optional(heading.parent, "id")
        html = _collect_section_html(heading)

        node = SectionNode(title=title, level=level, anchor=anchor, html=html)

        while stack and stack[-1].level >= level:
            stack.pop()

        if stack:
            stack[-1].children.append(node)
        else:
            sections.append(node)

        stack.append(node)

    return sections


def _iter_headings(root: Tag) -> Iterable[Tag]:
    for heading in root.find_all(_HEADING_RE):
        if heading.find_parent("nav"):
            continue
        if heading.find_parent(class_=re.compile(r"ltx_abstract")):
            continue
        yield heading


def _is_title_heading(heading: Tag) -> bool:
    classes = css_classes(heading)
    return "ltx_title_document" in classes


def _collect_section_html(heading: Tag) -> str | None:
    section = heading.find_parent("section")
    if not section:
        return None

    parts: list[str] = []
    started = False
    for child in section.children:
        if child == heading:
            started = True
            continue
        if not started:
            continue
        if isinstance(child, Tag) and child.name == "section":
            continue
        if isinstance(child, Tag) and any(
            cls.startswith("ltx_section") or cls.startswith("ltx_subsection") or cls.startswith("ltx_subsubsection")
            for cls in css_classes(child)
        ):
            continue
        if isinstance(child, NavigableString):
            text = str(child)
            if text.strip():
                parts.append(text)
            continue
        if isinstance(child, Tag):
            parts.append(str(child))
    html = "".join(parts).strip()
    return html or None
