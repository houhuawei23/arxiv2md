"""Tests for cli/output_finalize helpers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from arxiv2md_beta.cli.output_finalize import emit_result_json_line
from arxiv2md_beta.ingestion.finalize.persist import (
    format_output,
    resolve_paper_output_dir,
    write_split_markdown_sidecars,
)
from arxiv2md_beta.ingestion.results import IngestionMetadata, IngestionResult
from arxiv2md_beta.output.layout import build_output_basename
from arxiv2md_beta.params import ConvertParams


def test_format_output_with_tree() -> None:
    out = format_output("S", "T", "C", include_tree=True)
    assert "S" in out and "T" in out and "C" in out


def test_format_output_without_tree() -> None:
    out = format_output("S", "T", "C", include_tree=False)
    assert "T" not in out.split("\n\n")[1] if "\n\n" in out else True
    assert "S" in out and "C" in out


def test_build_output_basename_arxiv_ym() -> None:
    # YYYYMM truncates full YYYYMMDD submission date to 6-digit year-month.
    got = build_output_basename(
        "20200101",
        "Hello World Title Here",
        source="Arxiv",
        short=None,
        naming_scheme="arxiv-ym",
    )
    assert got == "202001-Arxiv-Hello-World-Title-Here"


def test_build_output_basename_arxiv_ym_with_short() -> None:
    got = build_output_basename(
        "20260603",
        "LimiX",
        source="Arxiv",
        short="2M",
        naming_scheme="arxiv-ym",
    )
    assert got == "202606-Arxiv-2M-LimiX"


def test_resolve_paper_output_dir_from_metadata(tmp_path: Path) -> None:
    sub = tmp_path / "out"
    sub.mkdir()
    meta = IngestionMetadata(paper_output_dir=sub, submission_date="2020-01-01", title="T")
    got = resolve_paper_output_dir(meta, tmp_path, source="Arxiv", short=None)
    assert got == sub


@pytest.mark.asyncio
async def test_write_split_markdown_sidecars(tmp_path: Path) -> None:
    r = IngestionResult(
        summary="s",
        sections_tree="",
        content="c",
        content_references="refs",
        content_appendix="app",
    )
    await write_split_markdown_sidecars(tmp_path, "paper.md", r, naming_scheme="classic")
    assert (tmp_path / "paper-References.md").read_text() == "refs"
    assert (tmp_path / "paper-Appendix.md").read_text() == "app"


@pytest.mark.asyncio
async def test_write_split_markdown_sidecars_arxiv_ym_fixed(tmp_path: Path) -> None:
    r = IngestionResult(
        summary="s",
        sections_tree="",
        content="c",
        content_references="refs",
        content_appendix="app",
    )
    await write_split_markdown_sidecars(tmp_path, "paper.md", r, naming_scheme="arxiv-ym")
    assert (tmp_path / "References.md").read_text() == "refs"
    assert (tmp_path / "Appendix.md").read_text() == "app"


def test_emit_result_json_line_disabled(capsys: pytest.CaptureFixture[str]) -> None:
    p = ConvertParams(
        input_text="x",
        parser="html",
        output=None,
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
    )
    emit_result_json_line(Path("/tmp"), params=p, structured=None)
    assert "ARXIV2MD_RESULT_JSON" not in capsys.readouterr().out


@pytest.mark.asyncio
async def test_finalize_convert_output_writes_md(tmp_path: Path) -> None:
    from arxiv2md_beta.cli.output_finalize import finalize_convert_output

    # Body above the stub quality-gate thresholds (stub_min_bytes=5000).
    body = "Real body content. " * 400
    result = IngestionResult(summary="Sum", sections_tree="", content=body)
    meta = IngestionMetadata(
        submission_date="20200101",
        title="Hello World Title Here",
    )
    params = ConvertParams(
        input_text="1234.5678",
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
            fallback_md_stem="1234.5678",
            pdf_fetch=("1234.5678", None),
            log_local_success=False,
        )
    assert out.is_dir()
    mds = list(out.glob("*.md"))
    assert mds and mds[0].read_text(encoding="utf-8")
    # Completion sentinel: idempotency may only adopt a fully persisted dir.
    assert (out / ".arxiv2md-complete").exists()


@pytest.mark.asyncio
async def test_finalize_convert_output_honors_parser_override(tmp_path: Path) -> None:
    """--html-incomplete=fallback starts in HTML mode but completes via LaTeX.

    The manifest must report the parser that actually produced paper.md, not
    the CLI's original --parser value.
    """
    import json

    from arxiv2md_beta.cli.output_finalize import finalize_convert_output

    body = "Real body content. " * 400
    result = IngestionResult(summary="Sum", sections_tree="", content=body)
    meta = IngestionMetadata(
        arxiv_id="1234.5678",
        submission_date="20200101",
        title="Hello World Title Here",
        parser_override="latex",
    )
    params = ConvertParams(
        input_text="1234.5678",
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
            fallback_md_stem="1234.5678",
            pdf_fetch=None,
        )
    manifest = json.loads((out / "paper.manifest.json").read_text(encoding="utf-8"))
    assert manifest["parser"] == "latex"


def test_save_paper_metadata_failure_logs_exactly_once(tmp_path, caplog):
    """paper.yml save failure warns once (inside save_paper_metadata), not per wrapper."""
    import loguru

    from arxiv2md_beta.output.metadata.paper_yml import save_paper_metadata

    records: list[loguru.Record] = []

    def sink(message):
        records.append(message.record)

    handler_id = loguru.logger.add(sink, level="WARNING")
    try:
        with (
            patch(
                "arxiv2md_beta.output.metadata.paper_yml._metadata_to_paper_yml",
                return_value={"title": "T"},
            ),
            patch(
                "arxiv2md_beta.output.metadata.paper_yml.write_paper_yml_file",
                side_effect=OSError("disk full"),
            ),
        ):
            # Must not raise; the failure is best-effort by design.
            save_paper_metadata({"title": "T"}, tmp_path)
    finally:
        loguru.logger.remove(handler_id)

    warnings = [r for r in records if r["level"].name == "WARNING"]
    assert len(warnings) == 1
    assert "Failed to save paper.yml" in warnings[0]["message"]


@pytest.mark.asyncio
async def test_pdf_only_bypasses_stub_gate_and_downloads_pdf(tmp_path: Path) -> None:
    """The pdf_only flag must route to the dedicated finalize branch.

    Regression: the pdf-only fallback produced a ~150-byte stub note and
    relied on finalize to download the PDF — but the quality gate ran first
    and aborted the flow, so PDF-only papers died with exit 5 and no PDF.
    """
    from arxiv2md_beta.cli.output_finalize import finalize_convert_output
    from arxiv2md_beta.output.manifest import read_paper_manifest

    result = IngestionResult(summary="Sum", sections_tree="", content="tiny note")
    meta = IngestionMetadata(
        submission_date="20200101",
        title="PDF Only Paper",
        arxiv_id="1234.5678",
        pdf_only=True,
    )
    params = ConvertParams(
        input_text="1234.5678",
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

    async def fake_pdf(arxiv_id, output_path, version=None, use_cache=True, disable_tqdm=None):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"%PDF-1.4 fake")
        return output_path

    with patch(
        "arxiv2md_beta.ingestion.finalize.persist.fetch_arxiv_pdf",
        new=AsyncMock(side_effect=fake_pdf),
    ):
        out = await finalize_convert_output(
            result=result,
            metadata=meta,
            params=params,
            base_output_dir=tmp_path,
            fallback_md_stem="1234.5678",
            pdf_fetch=("1234.5678", None),
            log_local_success=False,
        )
    # No Markdown: the stub never lands on disk.
    assert not list(out.glob("*.md"))
    pdfs = list(out.glob("*.pdf"))
    assert pdfs and pdfs[0].read_bytes().startswith(b"%PDF")
    manifest = read_paper_manifest(out)
    assert manifest is not None
    assert manifest["status"] == "pdf_only"
    assert manifest["pdf_path"] == str(pdfs[0])
    assert manifest["markdown_file"] is None


@pytest.mark.asyncio
async def test_pdf_only_records_no_pdf_path_when_download_fails(tmp_path: Path) -> None:
    from arxiv2md_beta.cli.output_finalize import finalize_convert_output
    from arxiv2md_beta.exceptions import NetworkError
    from arxiv2md_beta.output.manifest import read_paper_manifest

    result = IngestionResult(summary="Sum", sections_tree="", content="tiny note")
    meta = IngestionMetadata(title="PDF Only Paper", arxiv_id="1234.5678", pdf_only=True)
    params = ConvertParams(
        input_text="1234.5678",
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
        new=AsyncMock(side_effect=NetworkError("network down", status_code=503)),
    ):
        out = await finalize_convert_output(
            result=result,
            metadata=meta,
            params=params,
            base_output_dir=tmp_path,
            fallback_md_stem="1234.5678",
            pdf_fetch=("1234.5678", None),
            log_local_success=False,
        )
    assert not list(out.glob("*.pdf"))
    manifest = read_paper_manifest(out)
    assert manifest is not None
    assert manifest["status"] == "pdf_only"
    assert manifest["pdf_path"] is None


async def test_pdf_fallback_output_swallows_failed_pdf_download(tmp_path: Path) -> None:
    """audit6 B9 regression: a failed PDF download must not raise.

    The TeX-failure fallback must not surface a raw NetworkError (exit 3) —
    the partial-success contract (PdfFallbackCompleted, exit 7) belongs to the
    caller, and the manifest + directory are still written.
    """
    from arxiv2md_beta.config import reset_settings_cache
    from arxiv2md_beta.exceptions import NetworkError
    from arxiv2md_beta.ingestion.finalize.persist import pdf_fallback_output
    from arxiv2md_beta.ingestion.query import ArxivQuery
    from arxiv2md_beta.output.manifest import read_paper_manifest
    from arxiv2md_beta.params import ConvertParams

    reset_settings_cache()
    query = ArxivQuery(
        input_text="2311.15127",
        arxiv_id="2311.15127",
        html_url="https://arxiv.org/abs/2311.15127",
        ar5iv_url="https://ar5iv.labs.arxiv.org/html/2311.15127",
    )
    params = ConvertParams(
        input_text="2311.15127",
        parser="latex",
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
    )
    with patch(
        "arxiv2md_beta.ingestion.finalize.persist.fetch_arxiv_pdf",
        new=AsyncMock(side_effect=NetworkError("network down", status_code=503)),
    ):
        paper_output_dir = await pdf_fallback_output(query=query, params=params)
    assert paper_output_dir.is_dir()
    assert not list(paper_output_dir.glob("*.pdf"))
    manifest = read_paper_manifest(paper_output_dir)
    assert manifest is not None
    assert manifest["status"] == "pdf_fallback"


def test_create_paper_output_dir_honours_naming_scheme(tmp_path: Path) -> None:
    from arxiv2md_beta.output.layout import create_paper_output_dir

    classic = create_paper_output_dir(tmp_path, "20250120", "A Paper", identity="id-classic", naming_scheme="classic")
    arxiv_ym = create_paper_output_dir(tmp_path, "20250120", "A Paper", identity="id-ym", naming_scheme="arxiv-ym")
    assert classic.name == "20250120-Arxiv-A-Paper"
    assert arxiv_ym.name == "202501-Arxiv-A-Paper"
