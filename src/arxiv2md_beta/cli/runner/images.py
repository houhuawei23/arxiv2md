"""Images command runner."""

from __future__ import annotations

from arxiv2md_beta.cli.params import ImagesParams
from arxiv2md_beta.config import get_settings
from arxiv2md_beta.exceptions import UserInputError
from arxiv2md_beta.images import process_images_async
from arxiv2md_beta.ingestion.query import parse_arxiv_input
from arxiv2md_beta.output.layout import determine_output_dir
from arxiv2md_beta.sources.latex.tex_source import fetch_and_extract_tex_source
from arxiv2md_beta.utils.logging_config import get_logger
from arxiv2md_beta.utils.timing import async_timed_operation

logger = get_logger()


async def run_images_flow(params: ImagesParams) -> None:
    """Download TeX source and write processed images only."""
    async with async_timed_operation("run_images_flow"):
        s = get_settings()
        raw = params.arxiv_input.strip()
        if not raw:
            raise UserInputError("arxiv input cannot be empty")
        query = parse_arxiv_input(raw)
        base_output_dir = determine_output_dir(params.output, settings=s)
        base_output_dir.mkdir(parents=True, exist_ok=True)

        logger.info(f"Images-only mode: arXiv {query.arxiv_id}")
        logger.info(f"Output root: {base_output_dir}")
        logger.info(f"Images subdirectory: {params.images_subdir}")

        # Images-only extraction: fetch the TeX source and run the same image
        # pipeline as full LaTeX ingestion, but no pandoc and no Markdown.
        tex_source_info = await fetch_and_extract_tex_source(
            query.arxiv_id,
            version=query.version,
            use_cache=not params.no_tex_cache,
        )
        if not tex_source_info.main_tex_file:
            logger.warning("No main .tex file found; processing image files discovered in the extract.")
        processed = await process_images_async(tex_source_info, base_output_dir, params.images_subdir)

        n = len(processed.image_map)
        logger.info(f"Processed {n} image(s) -> {processed.images_dir}")
        print(f"Images directory: {processed.images_dir}")
        print(f"Image count: {n}")
        if n:
            for i, rel in sorted(processed.image_map.items()):
                print(f"  [{i}] {rel}")


def run_images_sync(params: ImagesParams) -> None:
    """Run images-only flow in a fresh event loop (Typer entry)."""
    from arxiv2md_beta.network.http import run_async

    run_async(run_images_flow(params))
