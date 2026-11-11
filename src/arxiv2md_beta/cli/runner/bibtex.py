"""BibTeX command runner: extract → resolve → format → write.

The ``bibtex`` Typer command used to inline this whole flow in its body;
moving it here keeps the command a thin parameter shim like every other
runner-backed command, and gives the arXiv HTML fetch the same
``use_cache`` treatment as the other fetch sites (audit batch C1).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import typer


@dataclass(frozen=True)
class BibtexParams:
    """Inputs for the ``bibtex`` command (built by the Typer layer)."""

    arxiv_input: str
    output: Path | None
    resolve: bool
    use_cache: bool


async def run_bibtex_flow(params: BibtexParams) -> None:
    """Extract a bibliography from *params.arxiv_input* and export BibTeX.

    The input may be a local HTML/Markdown/text file or an arXiv id/URL
    (fetched through the shared HTML fetch + disk cache).
    """
    from arxiv2md_beta.citations import (
        export_bibtex,
        parse_citations_from_html,
        parse_citations_from_text,
    )
    from arxiv2md_beta.citations.formatter import format_bibtex_database
    from arxiv2md_beta.citations.models import CitationEntry
    from arxiv2md_beta.ingestion.query import parse_arxiv_input
    from arxiv2md_beta.network.fetch import fetch_arxiv_html

    # Check if input is a local file
    input_path = Path(params.arxiv_input)
    if input_path.exists():
        content = input_path.read_text(encoding="utf-8")
        if input_path.suffix.lower() in (".html", ".htm"):
            citations = parse_citations_from_html(content)
        else:
            # Assume plain text/markdown
            citations = parse_citations_from_text(content)
    else:
        # Fetch from arXiv; use_cache matches every other fetch site (the
        # shared ``--no-cache`` flag now reaches the bibtex path too).
        query = parse_arxiv_input(params.arxiv_input)
        html = await fetch_arxiv_html(
            query.html_url,
            arxiv_id=query.arxiv_id,
            version=query.version,
            ar5iv_url=query.ar5iv_url,
            use_cache=params.use_cache,
        )
        citations = parse_citations_from_html(html)

    if not citations:
        typer.echo("No citations found.", err=True)
        raise typer.Exit(code=1)

    if params.resolve:
        bibtex = await export_bibtex(citations, use_cache=params.use_cache)
    else:
        # Export without resolving: hand-built ``misc`` entries skip the
        # Crossref resolver layer entirely (no network, no disk cache).
        entries = [
            CitationEntry(
                key=c.key,
                raw_text=c.text,
                entry_type="misc",
            )
            for c in citations
        ]
        bibtex = format_bibtex_database(entries)

    if params.output:
        params.output.write_text(bibtex, encoding="utf-8")
        typer.echo(f"BibTeX exported to {params.output}")
    else:
        typer.echo(bibtex)


def run_bibtex_sync(params: BibtexParams) -> None:
    """Run bibtex flow in a fresh event loop (Typer entry)."""
    from arxiv2md_beta.network.http import run_async

    run_async(run_bibtex_flow(params))
