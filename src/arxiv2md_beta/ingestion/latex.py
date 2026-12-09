"""LaTeX ingestion pipeline for arXiv LaTeX -> Markdown with image support."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, cast

from arxiv2md_beta.config import get_settings
from arxiv2md_beta.exceptions import ParseError
from arxiv2md_beta.ingestion.results import IngestionMetadata, IngestionResult
from arxiv2md_beta.network.arxiv_api import author_display_names_from_metadata, fetch_arxiv_metadata
from arxiv2md_beta.params import ConvertParams
from arxiv2md_beta.sources.latex.enrichment import merge_tex_affiliations_if_configured
from arxiv2md_beta.sources.latex.tex_source import TexSourceNotFoundError, fetch_and_extract_tex_source
from arxiv2md_beta.utils.logging_config import get_logger
from arxiv2md_beta.utils.timing import async_timed_operation

logger = get_logger()


async def ingest_paper(
    params: ConvertParams,
    query: Any,
    sections: list[str],
    base_output_dir: Path,
) -> tuple[IngestionResult, IngestionMetadata]:
    """Fetch, parse, and serialize an arXiv paper from LaTeX source into Markdown.

    Unified entry for the remote-LaTeX path (the CLI ``--parser latex`` mode).
    All flags travel on *params*; nothing is read back from mutated global
    settings.
    """
    arxiv_id = query.arxiv_id
    version = query.version
    async with async_timed_operation(f"ingest_paper_latex({arxiv_id})"):
        # Fetch metadata from API — on by default (canonical authors/dates);
        # ``--no-fetch-metadata`` or settings can turn it off for offline runs.
        api_metadata: dict[str, Any] = {}
        fetch = params.fetch_metadata
        fetch_enabled = get_settings().ingestion.fetch_arxiv_metadata if fetch is None else fetch
        if fetch_enabled:
            try:
                api_metadata = await fetch_arxiv_metadata(arxiv_id)
            except Exception as exc:  # noqa: BLE001 - metadata is enrichment only
                logger.warning(f"arXiv API metadata fetch failed for {arxiv_id}; using fallbacks: {exc}")
        fallback_title = get_settings().ingestion.latex_fallback_title
        title = api_metadata.get("title") or fallback_title
        submission_date = api_metadata.get("submission_date")

        # Create paper-specific output directory
        from arxiv2md_beta.output.layout import create_paper_output_dir

        paper_output_dir = create_paper_output_dir(
            base_output_dir,
            cast("str | None", submission_date),
            cast("str | None", title),
            source=params.source,
            short=params.short,
            identity=arxiv_id,
            naming_scheme=params.naming_scheme,
        )
        images_dir_name = get_settings().cli_defaults.images_subdir

        # Fetch and extract TeX source
        tex_source_info = await fetch_and_extract_tex_source(
            arxiv_id, version=version, use_cache=not params.no_cache, disable_tqdm=params.no_progress
        )

        if not tex_source_info.main_tex_file:
            raise TexSourceNotFoundError(f"No main LaTeX file found for {arxiv_id}")

        # Image processing + label map + include resolution + IR build are
        # shared with the local-LaTeX-archive path (ingestion.local.
        # _ingest_latex_archive). Replaces the legacy parse_latex_to_markdown +
        # format_paper + latex/structured chain with the unified IR pipeline
        # (LaTeXBuilder → PassPipeline → MarkdownEmitter + JsonEmitter).
        display_author_names = author_display_names_from_metadata(api_metadata)
        abstract_text = cast("str | None", api_metadata.get("summary"))

        from arxiv2md_beta.ingestion.build.builders import build_latex_from_tex_source

        doc = await build_latex_from_tex_source(
            tex_source_info,
            params=params,
            arxiv_id=arxiv_id,
            title=cast("str | None", title),
            authors=display_author_names or None,
            abstract=abstract_text,
            images_dir_name=images_dir_name,
            sections=sections,
            paper_output_dir=paper_output_dir,
            parse_error=lambda e: ParseError(f"Failed to parse LaTeX: {e}"),
        )

        # Shared finalize tail: split Markdown emission + paper.yml + structured export.
        from arxiv2md_beta.ingestion.finalize.finalize import FinalizeContext, finalize_ingestion_output

        merge_tex_affiliations_if_configured(api_metadata, tex_source_info)
        # Last: promote OpenAlex-profile affiliations only for authors the
        # per-paper sources (TeX) left without any affiliation.
        from arxiv2md_beta.network.author_enrichment import apply_openalex_affiliation_gap_fill

        apply_openalex_affiliation_gap_fill(api_metadata)
        # Same off-loop treatment as the local-archive paths (markdown emission,
        # YAML dump and JSON bundle are CPU/IO-bound).
        result, metadata = await asyncio.to_thread(
            finalize_ingestion_output,
            doc,
            FinalizeContext(
                params=params,
                arxiv_id=arxiv_id,
                paper_output_dir=paper_output_dir,
                paper_yml_data=dict(api_metadata),
                images_subdir=images_dir_name,
                version=version,
                extra_metadata={"submission_date": submission_date},
            ),
        )
        return result, metadata
