"""Tests for the incomplete-HTML-rendering detector and its reporting policy."""

from __future__ import annotations

from bs4 import BeautifulSoup

from arxiv2md_beta.sources.html.completeness import (
    detect_html_completeness,
    format_completeness_warning,
    report_completeness_issue,
)
from arxiv2md_beta.sources.html.parser import parse_arxiv_html


def _page(body: str, sections: int = 8) -> str:
    secs = "".join(
        f'<section class="ltx_section"><h2 class="ltx_title ltx_title_section">'
        f"{i} Section {i}</h2><p>Normal prose for section {i}.</p></section>"
        for i in range(1, sections + 1)
    )
    return (
        f'<html><body><div class="ltx_page"><h1 class="ltx_title">A Normal Paper</h1>{secs}{body}</div></body></html>'
    )


def test_normal_html_is_not_flagged() -> None:
    issue = detect_html_completeness(_page(""))
    assert issue is None


def test_leaked_tcolorbox_macro_is_flagged_high_confidence() -> None:
    # This is the real signature of the arXiv LaTeXML failure (2611.19230):
    # \definecolor / \newtcbox dumped as visible text where §5.2 should be.
    body = (
        '<section class="ltx_section"><h3 class="ltx_title">5.1 Results</h3>'
        "<p>\\definecolor ckfg HTML9A7B6C \\newtcbox cklesson {} "
        "\\newcolumntype Q[1]{} the renderer stopped here</p></section>"
    )
    issue = detect_html_completeness(_page(body, sections=4), parsed=None)
    assert issue is not None
    assert issue.confidence == "high"
    assert any(s.startswith("raw_tex_macro_dump:") for s in issue.signals)
    assert issue.section_count == 5
    assert issue.last_section == "5.1 Results"


def test_code_listing_macros_are_not_flagged() -> None:
    # A paper legitimately showing TeX source in a <pre> must not be flagged.
    body = "<pre>\\newcommand{\\foo}{1} \\definecolor{white}{rgb}{1,1,1}</pre>"
    assert detect_html_completeness(_page(body)) is None


def test_cluster_of_generic_macros_is_medium_confidence() -> None:
    body = "<p>\\newcommand{a}{1} \\renewcommand{b}{2} \\newlength{c} text</p>"
    issue = detect_html_completeness(_page(body))
    assert issue is not None
    assert issue.confidence == "medium"
    assert "many_raw_tex_commands" in issue.signals


def test_warning_message_contains_latex_remedy() -> None:
    body = "<p>\\newtcbox foo \\definecolor bar \\newcolumntype Q[1]{}</p>"
    issue = detect_html_completeness(_page(body, sections=5))
    assert issue is not None
    message = format_completeness_warning("2611.19230", issue)
    assert "2611.19230" in message
    assert "--parser latex" in message
    assert "--html-incomplete fallback" in message


def test_report_policy_ignore_is_silent() -> None:
    body = "<p>\\newtcbox foo \\definecolor bar \\newcolumntype Q[1]{}</p>"
    issue = detect_html_completeness(_page(body, sections=5))
    assert issue is not None
    assert report_completeness_issue(issue, "2611.19230", "ignore") is None


def test_report_policy_warn_returns_text() -> None:
    body = "<p>\\newtcbox foo \\definecolor bar \\newcolumntype Q[1]{}</p>"
    issue = detect_html_completeness(_page(body, sections=5))
    assert issue is not None
    assert "--parser latex" in (report_completeness_issue(issue, "2611.19230", "warn") or "")


def test_parse_arxiv_html_attaches_issue() -> None:
    body = "<p>\\newtcbox foo \\definecolor bar \\newcolumntype Q[1]{}</p>"
    parsed = parse_arxiv_html(_page(body, sections=5))
    assert parsed.completeness_issue is not None
    assert parsed.completeness_issue.confidence == "high"


def test_parse_arxiv_html_clean_page_has_no_issue() -> None:
    parsed = parse_arxiv_html(_page(""))
    assert parsed.completeness_issue is None


def test_detector_accepts_raw_html_string_and_empty_input() -> None:
    assert detect_html_completeness("") is None
    assert detect_html_completeness(BeautifulSoup("<html></html>", "html.parser")) is None
