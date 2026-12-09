"""Tests for the emitted-Markdown structural health check.

The byte-count stub gate cannot see a flattened table, a dangling image link or
leaked TeX, so these detectors run on the written product and only produce
non-fatal warnings. Every detector has a positive and a negative case here.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import loguru
import pytest

from arxiv2md_beta.sources.html.completeness import (
    detect_markdown_structure_issues,
    format_structure_warning,
    report_structure_issues,
)


def _kinds(markdown: str, **kwargs: object) -> set[str]:
    return {issue.kind for issue in detect_markdown_structure_issues(markdown, **kwargs)}


def test_clean_markdown_produces_no_issues(tmp_path: Path) -> None:
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "fig1.png").write_bytes(b"png")
    markdown = (
        "# A Paper\n\n## Section\n\n### Sub\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n"
        "![Fig 1](images/fig1.png)\n\n"
        r"Text with $x^2$ and \text{ok}."
    )
    assert detect_markdown_structure_issues(markdown, base_dir=tmp_path) == []


def test_raw_html_table_cell_detected() -> None:
    markdown = '<div class="ltx_inline-block ltx_markedasmath"><math>...</math></div>'
    issues = detect_markdown_structure_issues(markdown)
    assert [issue.kind for issue in issues] == ["raw_html_table_cell"]
    assert "ltx_inline-block" in issues[0].detail
    warning = format_structure_warning("2402.18272", issues[0])
    assert "mineru" in warning
    assert "2402.18272" in warning


def test_raw_latex_table_markup_detected() -> None:
    # 202401-IJCAI survey: a raw <table class="ltx_tabular ..."> row, 2k+ chars
    # with pipes. It must get the actionable "re-convert with mineru" warning
    # in addition to the generic long-line signature.
    markdown = '| <table class="ltx_tabular ltx_centering"> cell | ' + "x" * 2170 + " |\n"
    issues = detect_markdown_structure_issues(markdown)
    kinds = {issue.kind for issue in issues}
    assert {"raw_html_table_cell", "long_pipe_line"} <= kinds
    raw = next(issue for issue in issues if issue.kind == "raw_html_table_cell")
    assert "ltx_tabular" in format_structure_warning("202401-IJCAI", raw)
    assert "mineru" in format_structure_warning("202401-IJCAI", raw)


def test_missing_local_image_reports_each_missing_path(tmp_path: Path) -> None:
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "present.png").write_bytes(b"png")
    markdown = "![a](images/missing.png) ![b](fig.svg) ![ok](images/present.png)"
    issues = detect_markdown_structure_issues(markdown, base_dir=tmp_path)
    assert [issue.kind for issue in issues] == ["missing_image"]
    assert "images/missing.png" in issues[0].detail
    assert "fig.svg" in issues[0].detail
    assert "present.png" not in issues[0].detail


def test_remote_and_anchor_images_are_not_checked(tmp_path: Path) -> None:
    markdown = "![x](https://example.com/a.png) ![y](#anchor) ![z](data:image/png;base64,AAA)"
    assert detect_markdown_structure_issues(markdown, base_dir=tmp_path) == []


def test_residual_tex_macros_detected() -> None:
    markdown = (
        r"See \cref{sec:x}, \corremail{a@b}, \usepackage{amsmath}, "
        r"\documentclass{article}."
    )
    issues = detect_markdown_structure_issues(markdown)
    assert [issue.kind for issue in issues] == ["raw_tex_macro"]
    for macro in ("cref", "corremail", "usepackage", "documentclass"):
        assert "\\" + macro in issues[0].detail


def test_macros_owned_by_truncation_detector_are_not_reported_twice() -> None:
    # \newtcbox / \definecolor already trigger detect_html_completeness; the
    # product-side check must not add a second warning for the same command.
    markdown = r"\newtcbox{x} \definecolor{c}{rgb}{1,1,1}"
    assert detect_markdown_structure_issues(markdown) == []


def test_macros_in_fenced_code_are_not_flagged() -> None:
    markdown = "```tex\n\\usepackage{amsmath}\n\\cref{x}\n```\nNormal prose."
    assert detect_markdown_structure_issues(markdown) == []


def test_giant_pipe_line_detected() -> None:
    markdown = "| " + "x" * 2100 + " |\nNormal line."
    issues = detect_markdown_structure_issues(markdown)
    assert [issue.kind for issue in issues] == ["long_pipe_line"]
    assert "L1" in issues[0].detail
    assert "--force" in format_structure_warning("2402.18272", issues[0])
    # Negative cases: long without a pipe, and a pipe line below the threshold.
    assert detect_markdown_structure_issues("y" * 2100) == []
    assert detect_markdown_structure_issues("| a | b |") == []


def test_inline_heading_detected() -> None:
    markdown = "...text### 3.1 Method\n"
    issues = detect_markdown_structure_issues(markdown)
    assert [issue.kind for issue in issues] == ["inline_heading"]


def test_valid_headings_do_not_produce_inline_heading() -> None:
    # Regression: the old `\S#{2,}\s` pattern ate the first `#` of every valid heading
    # (36/36 Multi-Agent papers were falsely flagged). The hashes must be
    # preceded by a non-#/non-space character to count as glued text.
    markdown = "# Title\n## Section\n### Sub\n#### Tasks.\n"
    assert _kinds(markdown) == set()
    assert _kinds("  ## Indented heading\n") == set()


def test_broken_math_detected() -> None:
    issues = detect_markdown_structure_issues(r"Cost is $\<br>$ for all rows.")
    assert [issue.kind for issue in issues] == ["broken_math"]
    assert detect_markdown_structure_issues(r"Cost is $x$ for all rows.") == []


def test_independent_signatures_all_reported(tmp_path: Path) -> None:
    markdown = (
        r"\cref{sec:x}"
        + "\n"
        + '<div class="ltx_markedasmath">cell</div>\n'
        + "![f](gone.png)\n"
        + " glued## Heading\n"
        + r"value $\<br>$"
        + "\n"
        + "| "
        + "z" * 2100
        + " |\n"
    )
    assert _kinds(markdown, base_dir=tmp_path) == {
        "raw_html_table_cell",
        "missing_image",
        "raw_tex_macro",
        "long_pipe_line",
        "inline_heading",
        "broken_math",
    }


def test_report_structure_issues_logs_and_returns_summary_text() -> None:
    records: list[loguru.Record] = []

    def sink(message: object) -> None:
        records.append(message.record)  # type: ignore[attr-defined]

    handler_id = loguru.logger.add(sink, level="WARNING")
    try:
        issues = detect_markdown_structure_issues(r"\cref{sec:x}")
        warnings = report_structure_issues(issues, "2502.14321")
    finally:
        loguru.logger.remove(handler_id)
    assert len(warnings) == 1
    assert "2502.14321" in warnings[0]
    assert any(record["level"].name == "WARNING" for record in records)


@pytest.mark.asyncio
async def test_finalize_convert_output_surfaces_structure_warnings(tmp_path: Path) -> None:
    """Warnings ride the existing result.warnings/Summary channel, non-fatally."""
    from arxiv2md_beta.cli.output_finalize import finalize_convert_output
    from arxiv2md_beta.ingestion.results import IngestionMetadata, IngestionResult
    from arxiv2md_beta.params import ConvertParams

    body = "Real body content. " * 400 + '\n<div class="ltx_inline-block">cell</div>\n'
    result = IngestionResult(summary="Sum", sections_tree="", content=body)
    meta = IngestionMetadata(arxiv_id="2402.18272", submission_date="20240201", title="A Titled Paper")
    params = ConvertParams(
        input_text="2402.18272",
        parser="html",
        output=str(tmp_path),
        source="Arxiv",
        short=None,
        no_images=True,
        remove_refs=False,
        remove_inline_citations=False,
        section_filter_mode="exclude",
        sections=None,
        section=None,
        include_tree=False,
        emit_result_json=False,
        structured_output="none",
        emit_graph_csv=False,
    )
    with patch(
        "arxiv2md_beta.ingestion.finalize.persist.fetch_arxiv_pdf",
        new=AsyncMock(return_value=None),
    ):
        out = await finalize_convert_output(
            result=result,
            metadata=meta,
            params=params,
            base_output_dir=tmp_path,
            fallback_md_stem="2402.18272",
            pdf_fetch=None,
        )
    # Conversion still succeeds; the degraded structure is only reported.
    assert out.is_dir()
    assert list(out.glob("*.md"))
    assert any("mineru" in warning for warning in result.warnings)


def test_raw_html_block_detected() -> None:
    markdown = "Text before.\n\n<dl class='ltx_description'><dt>T</dt><dd>D</dd></dl>\n"
    kinds = _kinds(markdown)
    assert "raw_html_block" in kinds


def test_intentional_grid_html_is_not_raw_leak() -> None:
    """The multi-image grid emits <table>/<img> HTML on purpose."""
    markdown = '<table><tr><td><img src="images/a.png" width="100%" /></td></tr></table>'
    assert "raw_html_block" not in _kinds(markdown)


def test_clean_markdown_with_math_sup_is_not_raw_leak() -> None:
    markdown = "A claim$^{2}$ and $x^2$.\n"
    assert "raw_html_block" not in _kinds(markdown)
