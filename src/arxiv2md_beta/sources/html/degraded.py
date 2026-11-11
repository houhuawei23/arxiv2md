"""Degraded-LaTeXML heuristics: recover front matter from degraded arXiv HTML builds.

Style-violating TeX (e.g. ICML layout-check warnings) makes LaTeXML emit
non-semantic output — title/authors/abstract render as plain top-level
``ltx_para`` paragraphs instead of ``ltx_title`` / ``ltx_authors`` /
``ltx_abstract``. The helpers here locate those paragraphs so
``html.parser`` can still recover title/abstract and ``html.authors`` the
author list.
"""

from __future__ import annotations

import copy
import re

from arxiv2md_beta.utils.html_attrs import classes as css_classes

try:
    from bs4 import BeautifulSoup
    from bs4.element import Tag
except ImportError as exc:  # pragma: no cover - runtime dependency check
    from arxiv2md_beta.exceptions import UserInputError

    raise UserInputError("BeautifulSoup4 is required for HTML parsing (pip install beautifulsoup4).") from exc
# Boilerplate paragraphs LaTeXML/institutional templates emit when the source
# TeX violates the class style (e.g. ICML layout check); never paper titles.
_LAYOUT_WARNING_RE = re.compile(
    r"has been altered"
    r"|violates the .{0,40}?style"
    r"|do not change the (?:page )?layout"
    r"|not able to reliably undo"
    r"|offending package",
    re.I,
)


def _find_document_root(soup: BeautifulSoup) -> Tag:
    root = soup.find("article", class_=re.compile(r"ltx_document"))
    if root:
        return root  # type: ignore
    article = soup.find("article")
    if article:
        return article  # type: ignore
    if soup.body:
        return soup.body
    return soup


def _is_bold_only_para(para: Tag, allow_math: bool = False) -> bool:
    """True if the paragraph's visible text is (almost) entirely bold spans.

    Used to spot degraded-mode titles; by default paragraphs containing
    MathML are never candidates (author lines carry superscript affiliations
    as ``<math>``). With ``allow_math`` the math is ignored for the check.
    """
    bold_spans = para.find_all(class_=re.compile(r"ltx_font_bold"))
    if not bold_spans:
        return False
    bold_len = sum(len(s.get_text(strip=True)) for s in bold_spans)
    total_len = len(para.get_text(strip=True))
    if para.find("math") is not None:
        if not allow_math:
            return False
        math_len = sum(len(m.get_text(strip=True)) for m in para.find_all("math"))
        total_len -= math_len
    return total_len > 0 and bold_len >= max(total_len - 4, int(total_len * 0.9))


def _find_degraded_title_para(root: Tag) -> Tag | None:
    """Locate the title paragraph in degraded (non-semantic) LaTeXML output.

    Scans top-level ``ltx_para`` blocks before the first section and returns
    the first purely-bold, warning-free paragraph of plausible title length.
    """
    for child in root.children:
        if not isinstance(child, Tag):
            continue
        if child.name == "section":
            break
        if child.name != "div" or "ltx_para" not in css_classes(child):
            continue
        text = child.get_text(" ", strip=True)
        if not text or len(text) > 500 or _LAYOUT_WARNING_RE.search(text):
            continue
        if _is_bold_only_para(child):
            return child
    return None


def _extract_degraded_title(root: Tag) -> str | None:
    para = _find_degraded_title_para(root)
    if para is None:
        return None
    text = re.sub(r"\s+", " ", para.get_text(" ", strip=True)).strip()
    return text or None


def _find_degraded_abstract_para(root: Tag) -> Tag | None:
    r"""Locate the abstract paragraph in degraded LaTeXML output.

    The abstract is the last long top-level paragraph before the first
    section (short author/affiliation/thanks paragraphs don't qualify).
    Poster/teaser paragraphs don't qualify either: their visible text is
    almost entirely MathML (a TikZ picture's labels — taking one produced
    a "𝒟 \\mathcal{D} ℋ ..." glyph soup), or they embed title-block
    graphics and mix title/author lines into the text.
    """
    last_long: Tag | None = None
    for child in root.children:
        if not isinstance(child, Tag):
            continue
        if child.name == "section":
            break
        if child.name != "div" or "ltx_para" not in css_classes(child):
            continue
        if child.find(["img", "figure", "svg"]) is not None:
            continue
        if len(child.get_text(" ", strip=True)) >= 300 and _non_math_text_length(child) >= 200:
            last_long = child
    return last_long


def _non_math_text_length(para: Tag) -> int:
    r"""Visible character count of *para* excluding ``<math>`` content.

    MathML contributes both the unicode render and the ``x-tex`` annotation
    (``"𝒟 \\mathcal{D}"``), so a paragraph of pure math can be arbitrarily
    long by ``get_text`` while carrying no abstract prose at all.
    """
    working = copy.copy(para)
    for math in working.find_all("math"):
        math.decompose()
    return len(working.get_text(" ", strip=True))
