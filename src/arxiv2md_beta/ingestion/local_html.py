"""Local HTML file ingestion pipeline for processing saved HTML papers."""

from __future__ import annotations

import asyncio
from pathlib import Path

from arxiv2md_beta.config import get_settings
from arxiv2md_beta.exceptions import IngestionError
from arxiv2md_beta.ingestion.query import LocalHtmlQuery
from arxiv2md_beta.ingestion.results import IngestionMetadata, IngestionResult
from arxiv2md_beta.params import ConvertParams
from arxiv2md_beta.utils.logging_config import get_logger

logger = get_logger()


class LocalHtmlIngestionError(IngestionError):
    """Raised when local HTML ingestion fails."""

    pass


async def ingest_local_html(
    params: ConvertParams,
    query: LocalHtmlQuery,
    sections: list[str],
    base_output_dir: Path,
) -> tuple[IngestionResult, IngestionMetadata]:
    """Process a local HTML file and convert to Markdown via the IR pipeline."""
    from arxiv2md_beta.ingestion.build.builders import build_local_html_document

    source = params.source or query.source

    # Read HTML content and parse off the event loop (BS4 parse is CPU-bound).
    try:
        from arxiv2md_beta.sources.html.parser import parse_arxiv_html

        parsed = await asyncio.to_thread(
            lambda: parse_arxiv_html(query.html_path.read_text(encoding="utf-8", errors="ignore"))
        )
    except OSError as e:
        raise LocalHtmlIngestionError(f"Failed to read HTML file: {e}") from e
    except (ValueError, RuntimeError) as e:
        raise LocalHtmlIngestionError(f"Failed to parse HTML: {e}") from e

    # Use provided metadata or fall back to parsed
    title = parsed.title or query.title or query.html_path.stem
    submission_date = query.submission_date

    # Create paper-specific output directory
    from arxiv2md_beta.output.layout import create_paper_output_dir

    paper_output_dir = create_paper_output_dir(
        base_output_dir,
        submission_date,
        title,
        source=source,
        short=params.short,
        identity=str(query.html_path.resolve()),
        naming_scheme=params.naming_scheme,
    )
    images_dir_name = get_settings().cli_defaults.images_subdir
    arxiv_id = query.html_path.stem

    # Image copy + stem map + IR build are shared with the local-archive HTML
    # path (ingestion.local._ingest_html_archive).
    doc = await build_local_html_document(
        parsed,
        params=params,
        arxiv_id=arxiv_id,
        sections=sections,
        paper_output_dir=paper_output_dir,
        images_dir_name=images_dir_name,
        image_sources_dir=_find_associated_files_dir(query.html_path),
        build_error=lambda e: LocalHtmlIngestionError(f"Failed to build IR: {e}"),
        log_copied=True,
    )

    # Shared finalize tail: split Markdown emission + paper.yml + structured export.
    from arxiv2md_beta.ingestion.finalize.finalize import FinalizeContext, finalize_ingestion_output

    result, metadata = await asyncio.to_thread(
        finalize_ingestion_output,
        doc,
        FinalizeContext(
            params=params,
            arxiv_id=arxiv_id,
            paper_output_dir=paper_output_dir,
            paper_yml_data={
                "title": doc.metadata.title or title,
                "authors": [a.name for a in doc.metadata.authors],
                "abstract": doc.metadata.abstract_text,
                "submission_date": submission_date,
                "source": source,
                "html_path": str(query.html_path),
            },
            images_subdir=images_dir_name,
            extra_metadata={
                "submission_date": submission_date,
                "html_path": str(query.html_path),
            },
        ),
    )

    # Same truncation warning as the remote arXiv HTML path (e.g. a locally
    # saved LaTeXML page whose renderer bailed out mid-paper).
    from arxiv2md_beta.sources.html.completeness import report_completeness_issue

    warning = report_completeness_issue(parsed.completeness_issue, arxiv_id, params.incomplete_html)
    if warning is not None:
        result.warnings.append(warning)
    return result, metadata


def _find_associated_files_dir(html_path: Path) -> Path | None:
    """Locate the ``<stem>_files`` / ``.files`` / ``_resources`` sibling directory."""
    base_name = html_path.stem
    files_dir_patterns = [
        html_path.parent / f"{base_name}_files",
        html_path.parent / f"{base_name}.files",
        html_path.parent / f"{base_name}_resources",
    ]

    for pattern in files_dir_patterns:
        if pattern.exists() and pattern.is_dir():
            return pattern

    logger.debug(f"No associated files directory found for {html_path}")
    return None
