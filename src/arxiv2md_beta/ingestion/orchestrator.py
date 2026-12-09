"""Ingestion orchestrator for the IR pipeline.

Extracts the monolithic ``_process_arxiv_paper_ir()`` flow into a stateful
class with discrete, testable steps.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import subprocess
import unicodedata
from pathlib import Path
from typing import Any

from arxiv2md_beta.config import get_settings
from arxiv2md_beta.config.schema import AppSettings
from arxiv2md_beta.contracts import TexSourceInfo
from arxiv2md_beta.exceptions import (
    ImageProcessingError,
    NetworkError,
    ParseError,
    ParserNotAvailableError,
    StorageError,
)
from arxiv2md_beta.images import process_images_async
from arxiv2md_beta.ingestion.finalize.finalize import FinalizeContext, finalize_ingestion_output
from arxiv2md_beta.ingestion.query import ArxivQuery, collect_sections, parse_arxiv_input
from arxiv2md_beta.ingestion.results import IngestionMetadata, IngestionResult
from arxiv2md_beta.ir import HTMLBuilder
from arxiv2md_beta.ir.document import AuthorIR, DocumentIR
from arxiv2md_beta.ir.resolvers import ImageResolver
from arxiv2md_beta.ir.transforms import build_default_pipeline
from arxiv2md_beta.network.arxiv_api import (
    author_display_names_from_metadata,
    fetch_arxiv_metadata,
    fill_arxiv_metadata_defaults,
    resolve_submission_date,
    submission_date_from_new_style_arxiv_id,
)
from arxiv2md_beta.network.fetch import fetch_arxiv_html
from arxiv2md_beta.output.layout import create_paper_output_dir, determine_output_dir
from arxiv2md_beta.output.metadata.paper_yml import save_paper_metadata
from arxiv2md_beta.params import ConvertParams
from arxiv2md_beta.sources.html.completeness import report_completeness_issue
from arxiv2md_beta.sources.html.parser import ParsedArxivHtml, parse_arxiv_html
from arxiv2md_beta.sources.latex.enrichment import merge_tex_affiliations_if_configured
from arxiv2md_beta.sources.latex.tex_source import (
    fetch_and_extract_tex_source,
)
from arxiv2md_beta.utils.arxiv_ids import strip_version
from arxiv2md_beta.utils.logging_config import get_logger
from arxiv2md_beta.utils.performance import PerformanceMonitor

logger = get_logger()


class IngestionOrchestrator:
    """Orchestrate the full IR-pipeline ingestion flow for an arXiv paper.

    Usage::

        orch = IngestionOrchestrator(params)
        result, metadata = await orch.run()
    """

    def __init__(
        self,
        params: ConvertParams,
        settings: AppSettings | None = None,
        *,
        query: ArxivQuery | None = None,
        selected_sections: list[str] | None = None,
        base_output_dir: Path | None = None,
    ) -> None:
        """Optionally inject *settings* for tests; defaults to the process global.

        ``query`` / ``selected_sections`` / ``base_output_dir`` accept values
        already derived by the CLI runner's mode spec, so the shared
        ``_process_with`` front-half runs exactly once per paper instead of
        twice (the orchestrator used to re-parse the input, re-collect the
        section selection, and re-resolve/re-create the output dir).
        """
        self.params = params
        self._settings = settings or get_settings()
        self._ingestion_cfg = self._settings.ingestion

        # Precomputed runner context (None = derive it here). Resolving
        # eagerly keeps ``self._query`` etc. non-optional afterwards.
        self._query: ArxivQuery = query if query is not None else parse_arxiv_input(params.input_text.strip())
        self._selected_sections: list[str] = (
            selected_sections if selected_sections is not None else collect_sections(params.sections, params.section)
        )
        self._base_output_dir: Path = (
            base_output_dir if base_output_dir is not None else determine_output_dir(params.output, params.settings)
        )

        # Mutable pipeline state
        self._html: str = ""
        self._parsed: ParsedArxivHtml | None = None
        self._api_metadata: dict[str, Any] = {}
        self._display_author_names: list[str] = []
        self._submission_date: str | None = None
        self._tex_source_info: TexSourceInfo | None = None
        self._image_resolver: ImageResolver | None = None
        self._doc: DocumentIR | None = None
        self._paper_output_dir: Path | None = None
        self._images_dir_name: str = self._settings.cli_defaults.images_subdir
        self._images_dir: Path | None = None

        # Section-filter state
        self._include_abstract: bool = True

        self._performance = PerformanceMonitor()

    # ── Public entry point ─────────────────────────────────────────────

    async def run(self) -> tuple[IngestionResult, IngestionMetadata]:
        """Execute the full pipeline and return (result, metadata).

        Three stages:
        1. **acquire** — parse the query, speculatively start the TeX
           download, fetch HTML + API metadata in parallel (no HTML rendering
           degrades in order: LaTeX conversion, then the PDF-only fallback);
        2. **build** — filter sections, create the output directory, await
           the TeX download + image processing, then build/transform the IR
           (CPU-bound steps offloaded);
        3. **finalize** — the shared emission tail
           (:func:`finalize_ingestion_output`).

        Any failure in stages 1–2 reaps the in-flight TeX download via
        :meth:`_reap_tex_task` before propagating.
        """
        # ── Stage 1: acquire source + metadata ────────────────────────────
        # The TeX download depends only on the arXiv id — start it now so it
        # overlaps the HTML fetch + parse phase instead of serializing after it.
        tex_task = self._start_tex_fetch()
        # HTML 与 API 元数据相互独立，并行获取以减少网络等待
        try:
            await self._fetch_html_and_metadata()
        except BaseException:
            await self._reap_tex_task(tex_task)
            raise
        if self._parsed is None:
            # No HTML rendering anywhere: degrade in order — full LaTeX
            # conversion when the TeX source exists, otherwise the PDF-only
            # minimal output (directory + paper.yml + stub paper.md + PDF).
            latex = await self._try_latex_fallback(tex_task)
            if latex is not None:
                # params.parser is still "html" (the CLI default); record that
                # the emitted Markdown actually came from the TeX source so the
                # manifest does not claim parser: html.
                latex[1].parser_override = "latex"
                return latex
            await self._reap_tex_task(tex_task)
            return await self._run_pdf_only_fallback()

        # An HTML rendering can be silently truncated by arXiv's LaTeXML
        # renderer (leaked raw TeX macros in the body). The parser only records
        # the finding; here we honor the --html-incomplete policy. The stub
        # gate cannot catch this — the output is large, just incomplete.
        html_issue = self._parsed.completeness_issue
        if html_issue is not None and self.params.incomplete_html == "fallback":
            logger.warning(
                f"[{self._query.arxiv_id}] HTML appears incomplete "
                "(--html-incomplete=fallback); re-converting from TeX source..."
            )
            latex = await self._try_latex_fallback(tex_task)
            if latex is not None:
                # The CLI still holds params.parser="html"; tell persistence
                # which parser actually produced the Markdown being written.
                latex[1].parser_override = "latex"
                logger.info(f"[{self._query.arxiv_id}] LaTeX fallback succeeded; discarding incomplete HTML result.")
                return latex
            logger.warning(
                f"[{self._query.arxiv_id}] LaTeX fallback unavailable; continuing with incomplete HTML rendering."
            )

        # ── Stage 2: build the IR ─────────────────────────────────────────
        try:
            self._filter_sections()
            self._setup_output_dir()
            await self._fetch_tex_and_images(tex_task)
        except BaseException:
            await self._reap_tex_task(tex_task)
            raise
        # CPU-bound steps (BS4 parse, IR build, transform pipeline, emission) are
        # offloaded so the event loop can advance other papers in batch mode.
        logger.info(f"[{self._query.arxiv_id}] Building IR from HTML (CPU-bound, may take a while)...")
        with self._performance.stage("build_ir"):
            await asyncio.to_thread(self._build_ir)
        with self._performance.stage("enrich_metadata"):
            await asyncio.to_thread(self._enrich_metadata)
        logger.info(f"[{self._query.arxiv_id}] Running transform passes...")
        with self._performance.stage("transform_ir"):
            await asyncio.to_thread(self._run_transforms)
        # Abstract normalization (heading strip + filter + duplicate drop)
        # moved into the shared finalize tail (audit6 B8) so all four input
        # paths behave identically.

        # ── Stage 3: finalize (shared emission tail) ──────────────────────
        logger.info(f"[{self._query.arxiv_id}] Emitting markdown and writing outputs...")
        with self._performance.stage("emit_markdown"):
            # The same shared tail as the LaTeX / local ingestion paths
            # (ingestion.finalize.finalize.finalize_ingestion_output) — one
            # implementation instead of a drifted second one. Emission and
            # the structured-export deep copy are CPU/disk-bound: offload the
            # whole tail so concurrent batch papers keep making progress.
            assert self._doc is not None
            assert self._paper_output_dir is not None
            result, metadata = await asyncio.to_thread(
                finalize_ingestion_output,
                self._doc,
                FinalizeContext(
                    params=self.params,
                    arxiv_id=self._query.arxiv_id,
                    paper_output_dir=self._paper_output_dir,
                    paper_yml_data=self._build_paper_yml_data(),
                    images_subdir=self._images_dir_name,
                    version=self._query.version,
                    extra_metadata={"submission_date": self._submission_date},
                    include_abstract_in_tree=self._include_abstract and bool(self._parsed.abstract),
                ),
            )
        # Log + surface the truncation warning in the CLI summary so a batch
        # operator sees it without digging through per-run log files. The
        # parser detection itself is pure; policy is applied here.
        warning = report_completeness_issue(html_issue, self._query.arxiv_id, self.params.incomplete_html)
        if warning is not None:
            result.warnings.append(warning)

        result.performance = self._performance.snapshot()
        metadata.performance = result.performance
        return result, metadata

    # ── Step 0: Parse query ────────────────────────────────────────────

    async def _try_latex_fallback(
        self,
        tex_task: asyncio.Task | None,
    ) -> tuple[IngestionResult, IngestionMetadata] | None:
        """LaTeX tier of the degradation chain (HTML → LaTeX → PDF-only).

        Runs when no HTML rendering exists but the TeX source may: awaits the
        speculative TeX download (which also warms the cache), then reuses the
        remote-LaTeX pipeline — its own source fetch hits the warm cache and
        it emits a full Markdown conversion. ``None`` means "no usable TeX
        either (or the LaTeX conversion failed)", sending the caller to the
        PDF-only tier.
        """
        from arxiv2md_beta.ingestion.latex import ingest_paper

        try:
            if tex_task is not None:
                await tex_task
            logger.info(f"[{self._query.arxiv_id}] No HTML rendering; trying LaTeX source conversion...")
            return await ingest_paper(self.params, self._query, self._selected_sections, self._base_output_dir)
        except NetworkError as e:
            # Includes TexSourceNotFoundError (404 / PDF-only submissions).
            logger.warning(f"[{self._query.arxiv_id}] LaTeX source unavailable: {e}")
            return None
        except ParserNotAvailableError as e:
            # Missing Pandoc/pypandoc is an environment problem, not a source
            # problem: say so instead of the generic "conversion failed".
            logger.warning(
                f"[{self._query.arxiv_id}] LaTeX fallback unavailable ({e}); "
                "install Pandoc + `uv sync --extra latex` to enable it."
            )
            return None
        except (
            ImageProcessingError,
            StorageError,
            ParseError,
            OSError,
            ValueError,
            TypeError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as e:
            logger.warning(f"[{self._query.arxiv_id}] LaTeX fallback conversion failed: {e}")
            return None

    async def _fetch_abs_page_metadata(self) -> dict[str, Any]:
        """Best-effort title/authors/abstract/date from the abs landing page.

        PDF-only papers never yield an HTML rendering, so when the Atom API is
        disabled or failed, the abs page is the only metadata source — without
        it the output directory and ``paper.yml`` are named from the bare id.
        Mirrors ``_fetch_api_metadata``'s enrichment-only contract: any failure
        degrades to a warning, never aborts the fallback.
        """
        from arxiv2md_beta.network.arxiv_abs_html import parse_abs_page_metadata
        from arxiv2md_beta.network.author_enrichment import fetch_abs_html

        try:
            html = await fetch_abs_html(strip_version(self._query.arxiv_id))
            if not html:
                return {}
            return parse_abs_page_metadata(html)
        except Exception as e:  # noqa: BLE001 — enrichment only, same as _fetch_api_metadata
            logger.warning(f"abs-page metadata fetch failed for {self._query.arxiv_id}: {e}")
            return {}

    async def _run_pdf_only_fallback(self) -> tuple[IngestionResult, IngestionMetadata]:
        """Last tier of the degradation chain: PDF-only minimal output.

        Reached only when both the HTML rendering and the TeX source are
        unavailable (likely a PDF-only submission). Creates the output
        directory (named from API metadata), saves ``paper.yml``, and returns
        a stub result so ``finalize_convert_output`` writes ``paper.md`` and
        downloads the PDF. Content conversion is impossible — there is nothing
        to parse.
        """
        self._submission_date = self._api_metadata.get("submission_date") or (
            submission_date_from_new_style_arxiv_id(self._query.arxiv_id)
        )
        self._display_author_names = author_display_names_from_metadata(self._api_metadata)
        title = self._api_metadata.get("title")
        abstract_text = self._api_metadata.get("summary")

        if not title or not self._display_author_names:
            abs_meta = await self._fetch_abs_page_metadata()
            title = title or abs_meta.get("title")
            abstract_text = abstract_text or abs_meta.get("summary")
            if not self._display_author_names:
                self._display_author_names = list(abs_meta.get("authors", []))
            if not self._submission_date:
                m = re.match(r"(\d{4})[/-](\d{2})[/-](\d{2})", str(abs_meta.get("date") or ""))
                if m:
                    self._submission_date = "".join(m.groups())
        title = title or strip_version(self._query.arxiv_id)

        base_output_dir = self._base_output_dir
        base_output_dir.mkdir(parents=True, exist_ok=True)
        self._paper_output_dir = create_paper_output_dir(
            base_output_dir,
            self._submission_date,
            title,
            source=self.params.source,
            short=self.params.short,
            identity=self._query.arxiv_id,
            naming_scheme=self.params.naming_scheme,
        )

        summary_lines = [f"# Title: {title}", f"- ArXiv: {self._query.arxiv_id}"]
        if self._query.version:
            summary_lines.append(f"- Version: {self._query.version}")
        if self._display_author_names:
            summary_lines.append("- Authors:")
            summary_lines.extend(f"  - {name}" for name in self._display_author_names)
        summary_lines.append("- Sections: 0")
        summary_lines.append("- Estimated tokens: 1")
        summary = "\n".join(summary_lines)

        note = (
            "No HTML rendering or TeX source available for this paper "
            "(likely a PDF-only submission). Only metadata and the PDF were saved.\n"
        )
        result = IngestionResult(
            summary=summary,
            sections_tree="Sections:",
            content=note,
        )

        paper_meta = dict(self._api_metadata)
        paper_meta.setdefault("title", title)
        if abstract_text and not paper_meta.get("summary"):
            paper_meta["summary"] = abstract_text
        paper_meta = fill_arxiv_metadata_defaults(paper_meta, strip_version(self._query.arxiv_id))
        try:
            save_paper_metadata(paper_meta, self._paper_output_dir)
        except (OSError, ValueError, TypeError) as e:
            logger.warning(f"Failed to save paper.yml: {e}")

        metadata = IngestionMetadata(
            arxiv_id=self._query.arxiv_id,
            title=title,
            authors=self._display_author_names,
            abstract=abstract_text,
            submission_date=self._submission_date,
            paper_output_dir=self._paper_output_dir,
            structured_export={},
            pdf_only=True,
        )
        return result, metadata

    # ── Step 1: Fetch HTML ─────────────────────────────────────────────

    async def _fetch_html(self) -> None:
        self._html = await fetch_arxiv_html(
            self._query.html_url,
            arxiv_id=self._query.arxiv_id,
            version=self._query.version,
            ar5iv_url=self._query.ar5iv_url,
            use_cache=not self.params.no_cache,
        )

    # ── Step 2: Parse HTML ─────────────────────────────────────────────

    async def _repair_labelless_svgs(self) -> None:
        """Swap label-less picture SVGs for their ar5iv counterparts.

        Detection is content-based (see ``html.svg_repair``): only figure
        SVGs whose foreignObject labels came out empty are repaired, matched
        by LaTeXML's shared element ids. Network errors degrade to a warning
        — an unrepaired figure still converts, just without labels.
        """
        from arxiv2md_beta.exceptions import NonRetryableNetworkError
        from arxiv2md_beta.network.download import fetch_text_with_retries
        from arxiv2md_beta.sources.html.svg_repair import labelless_picture_svg_spans, substitute_svgs_from_ar5iv

        spans = labelless_picture_svg_spans(self._html)
        if not spans:
            return
        arxiv_id = strip_version(self._query.arxiv_id)
        logger.info(
            f"[{self._query.arxiv_id}] {len(spans)} inline SVG figure(s) lost their labels "
            f"(arXiv LaTeXML bug); fetching ar5iv rendering to repair"
        )
        ar5iv_url = self._query.ar5iv_url or f"https://ar5iv.labs.arxiv.org/html/{arxiv_id}"
        try:
            ar5iv_html = await fetch_text_with_retries(
                ar5iv_url,
                label=f"fetch ar5iv HTML {ar5iv_url}",
                not_found_error=lambda: NonRetryableNetworkError(
                    f"No ar5iv rendering available for {arxiv_id}",
                    status_code=404,
                ),
            )
            self._html, replaced = substitute_svgs_from_ar5iv(self._html, ar5iv_html)
        except NetworkError as e:
            logger.warning(f"[{self._query.arxiv_id}] ar5iv fetch failed; keeping label-less SVGs: {e}")
            return
        logger.info(f"[{self._query.arxiv_id}] Repaired {replaced}/{len(spans)} label-less SVG figure(s) from ar5iv")

    def _parse_html(self) -> None:
        self._parsed = parse_arxiv_html(self._html)

    # ── Step 3: Fetch API metadata ─────────────────────────────────────

    async def _fetch_api_metadata(self) -> None:
        # ``--fetch-metadata/--no-fetch-metadata`` overrides the settings
        # default (``ingestion.fetch_arxiv_metadata``, on by default) — the
        # Atom API is the authoritative author/date source (default-on).
        fetch = self.params.fetch_metadata
        enabled = self._ingestion_cfg.fetch_arxiv_metadata if fetch is None else fetch
        if not enabled:
            self._api_metadata = {}
            return
        self._api_metadata = await fetch_arxiv_metadata(self._query.arxiv_id)

    async def _fetch_html_and_metadata(self) -> None:
        """并行下载 HTML 与获取 API 元数据；HTML 解析后合并作者/日期信息。

        HTML 拉取失败（无 HTML 渲染的 PDF-only 论文）不终止流程：
        ``self._parsed`` 留空，后续走 ``_run_pdf_only_fallback`` 最小产物路径。
        """  # noqa: D415
        html_task = asyncio.create_task(self._fetch_html())
        metadata_task = asyncio.create_task(self._fetch_api_metadata())
        try:
            await metadata_task
        except asyncio.CancelledError:
            html_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, NetworkError, OSError):
                await html_task
            raise
        except Exception as exc:
            # Metadata is an enrichment, not a requirement: degrade to
            # HTML-parsed authors/date instead of failing the whole conversion.
            logger.warning(f"arXiv API metadata fetch failed; falling back to HTML metadata: {exc}")
            self._api_metadata = {}
        try:
            await html_task
        except NetworkError as exc:
            logger.warning(f"No usable HTML rendering for {self._query.arxiv_id}: {exc}")
            logger.warning("Falling back to PDF-only minimal output (paper.yml + stub paper.md + PDF).")
            return
        # arXiv's LaTeXML build sometimes drops every TikZ label, leaving
        # shape-only picture SVGs; borrow ar5iv's rendering of the same
        # figures before parsing. Best-effort: on any failure keep the
        # original HTML (figures just come out without labels).
        await self._repair_labelless_svgs()
        await asyncio.to_thread(self._parse_html)

        self._display_author_names = author_display_names_from_metadata(self._api_metadata)
        if not self._display_author_names and self._parsed is not None:
            self._display_author_names = [a.name for a in self._parsed.authors]

        # Date priority: Atom API published (v1) → HTML page date (only when
        # its year-month agrees with the id) → id-derived YYMM. See
        # resolve_submission_date for the mismatch rationale.
        self._submission_date = resolve_submission_date(
            api_date=self._api_metadata.get("submission_date"),
            html_date=self._parsed.submission_date if self._parsed is not None else None,
            arxiv_id=self._query.arxiv_id,
        )

        if self._parsed is not None and not self._parsed.title and self._api_metadata.get("title"):
            self._parsed.title = self._api_metadata["title"]
        # Degraded LaTeXML builds can also drop \abstract entirely (the only
        # abstract-like paragraph is a TikZ poster's math-label soup, which
        # the parser now rejects) — fall back to the API summary so the
        # Abstract section and paper.yml carry the real abstract. Author-written
        # Atom summaries contain inline LaTeX macros (arXiv 2611.41696's
        # "\emph{...}" / "{\em ...}" / "~"), so render those to Markdown before
        # the text becomes a plain TextIR in the HTML builder.
        if self._parsed is not None and not self._parsed.abstract and self._api_metadata.get("summary"):
            from arxiv2md_beta.utils.latex_inline import latex_summary_to_markdown

            summary = re.sub(r"\s+", " ", self._api_metadata["summary"]).strip()
            self._parsed.abstract = latex_summary_to_markdown(summary)

    # ── Step 4: Filter sections ────────────────────────────────────────

    def _filter_sections(self) -> None:
        """Derive abstract inclusion from the (already-resolved) section selection."""
        # Determine whether abstract should be included
        abstract_key = self._ingestion_cfg.abstract_section_title.lower()
        selected_lower = [s.lower() for s in self._selected_sections]
        if self.params.section_filter_mode == "exclude":
            self._include_abstract = abstract_key not in selected_lower
        else:
            self._include_abstract = not self._selected_sections or abstract_key in selected_lower

    # ── Step 5: Setup output directory ─────────────────────────────────

    def _setup_output_dir(self) -> None:
        assert self._parsed is not None

        self._paper_output_dir = create_paper_output_dir(
            self._base_output_dir,
            self._submission_date,
            self._parsed.title,
            source=self.params.source,
            short=self.params.short,
            identity=self._query.arxiv_id,
            naming_scheme=self.params.naming_scheme,
        )
        self._images_dir = self._paper_output_dir / self._images_dir_name
        self._images_dir.mkdir(parents=True, exist_ok=True)

    # ── Step 6: Fetch TeX source and process images ────────────────────

    def _wants_tex_source(self) -> bool:
        """True when the TeX source will be fetched (images or affiliations)."""
        if not self.params.no_images:
            return True
        return bool(
            self._ingestion_cfg.enrich_affiliations_from_tex
            and self._ingestion_cfg.fetch_tex_for_affiliations_when_no_images
        )

    def _start_tex_fetch(self) -> asyncio.Task | None:
        """Start the TeX download concurrently with the HTML/metadata phase.

        The download depends only on the arXiv id, so it can run while the
        HTML is being fetched and parsed; the result is consumed later by
        ``_fetch_tex_and_images``.
        """
        if not self._wants_tex_source():
            return None
        return asyncio.create_task(
            fetch_and_extract_tex_source(
                self._query.arxiv_id,
                version=self._query.version,
                use_cache=not self.params.no_cache,
                disable_tqdm=self.params.no_progress,
            )
        )

    async def _fetch_tex_and_images(self, tex_task: asyncio.Task | None = None) -> None:
        assert self._paper_output_dir is not None
        image_map: dict[int, Path] = {}
        image_stem_map: dict[str, Path] = {}

        if not self.params.no_images:
            try:
                tex: TexSourceInfo
                if tex_task is not None:
                    tex = await tex_task
                else:
                    tex = await fetch_and_extract_tex_source(
                        self._query.arxiv_id,
                        version=self._query.version,
                        use_cache=not self.params.no_cache,
                        disable_tqdm=self.params.no_progress,
                    )
                self._tex_source_info = tex
                # 使用异步并行图像处理（CPU-bound 任务卸载到进程池）
                processed = await process_images_async(
                    tex,
                    self._paper_output_dir,
                    self._images_dir_name,
                    disable_tqdm=self.params.no_progress or None,
                    max_concurrency=self.params.concurrency,
                )
                image_map = processed.image_map
                image_stem_map = processed.stem_to_image_path
            except NetworkError as e:
                # Includes TexSourceNotFoundError and the bare NetworkError the
                # mirror-fallback path re-raises (e.g. 429 on both hosts).
                # Image fetching is best-effort: the HTML conversion must
                # finish without images rather than abort.
                logger.warning(f"TeX source unavailable; converting without images: {e}")
            except (
                ImageProcessingError,
                StorageError,
                OSError,
                ValueError,
                TypeError,
                RuntimeError,
                subprocess.TimeoutExpired,
            ) as e:
                logger.warning(f"Failed to process images: {e}")

        # Affiliation-only TeX fetch
        if (
            self._ingestion_cfg.enrich_affiliations_from_tex
            and self._tex_source_info is None
            and self.params.no_images
            and self._ingestion_cfg.fetch_tex_for_affiliations_when_no_images
        ):
            try:
                if tex_task is not None:
                    self._tex_source_info = await tex_task
                else:
                    self._tex_source_info = await fetch_and_extract_tex_source(
                        self._query.arxiv_id,
                        version=self._query.version,
                        use_cache=not self.params.no_cache,
                        disable_tqdm=self.params.no_progress,
                    )
            except NetworkError as e:
                logger.debug(f"No TeX source available for affiliation enrichment: {e}")
            except (OSError, ValueError, TypeError, RuntimeError, subprocess.TimeoutExpired) as e:
                logger.warning(f"TeX fetch for affiliations failed: {e}")

        self._image_resolver = ImageResolver(
            index_map=image_map,
            stem_map=image_stem_map,
        )

    # ── Step 7: Build IR ───────────────────────────────────────────────

    def _build_ir(self) -> None:
        assert self._parsed is not None
        assert self._paper_output_dir is not None
        builder = HTMLBuilder(
            image_resolver=self._image_resolver,
            images_subdir=self._images_dir_name,
        )
        # 直接复用 parse_arxiv_html 的解析结果，避免 builder 再次解析完整 HTML
        self._doc = builder.build(self._parsed, arxiv_id=self._query.arxiv_id)
        if self._image_resolver is not None:
            # Shared with the local / LaTeX paths (audit6 B4) — same step,
            # same ordering (before transforms / emitters) as before.
            from arxiv2md_beta.ingestion.build.builders import populate_assets

            populate_assets(self._doc, self._image_resolver, self._paper_output_dir)
        # Inline <svg> figures collected by the builder are persisted here
        # (the builder itself performs no file I/O).
        from arxiv2md_beta.ingestion.finalize.finalize import persist_inline_svgs

        persist_inline_svgs(self._doc, self._paper_output_dir)

    # ── Step 8: Enrich metadata ────────────────────────────────────────

    def _enrich_metadata(self) -> None:
        assert self._doc is not None
        assert self._parsed is not None
        if self._submission_date:
            self._doc.metadata.submission_date = self._submission_date

        if self._display_author_names:
            self._merge_affiliations()

        if not self._doc.metadata.title and self._parsed.title:
            self._doc.metadata.title = self._parsed.title

    def _merge_affiliations(self) -> None:
        """Merge API + HTML + TeX affiliations into doc.metadata.authors."""
        assert self._doc is not None
        assert self._parsed is not None

        def _norm(s: str) -> str:
            return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower().strip()

        # API affiliations (preferred)
        api_affil_map: dict[str, list[str]] = {}
        for a in self._api_metadata.get("authors", []):
            if isinstance(a, dict) and a.get("name"):
                affils = a.get("affiliations", [])
                if not affils and a.get("affiliation"):
                    affils = [x.strip() for x in a["affiliation"].split(";") if x.strip()]
                api_affil_map[_norm(a["name"])] = affils

        # HTML-parsed affiliations (fallback)
        html_affil_map: dict[str, list[str]] = {}
        for a in self._parsed.authors:
            html_affil_map[_norm(a.name)] = a.affiliations

        # Merge: non-empty API affiliations first, HTML as supplement.
        # API authors whose affiliations are empty (OpenAlex values are parked
        # for gap-fill) must not mask the HTML-parsed ones.
        merged: dict[str, list[str]] = {}
        for key, affils in api_affil_map.items():
            if affils:
                merged[key] = list(affils)
        for key, affils in html_affil_map.items():
            if key not in merged:
                merged[key] = affils

        self._doc.metadata.authors = [
            AuthorIR(
                name=n,
                affiliations=merged.get(_norm(n), []),
            )
            for n in self._display_author_names
        ]

    # ── Step 9: Run transform passes ───────────────────────────────────

    def _run_transforms(self) -> None:
        assert self._doc is not None
        pipeline = build_default_pipeline(
            parser="html",
            section_filter_mode=self.params.section_filter_mode,
            selected_sections=self._selected_sections,
            remove_refs=self.params.remove_refs,
            reference_section_titles=self._ingestion_cfg.reference_section_titles,
        )
        self._doc = pipeline.run(self._doc)

    # ── Step 11: Emit markdown ─────────────────────────────────────────

    # ── Step 12: paper.yml payload ─────────────────────────────────────

    def _build_paper_yml_data(self) -> dict[str, Any]:
        """Assemble the paper.yml payload from API + HTML + TeX sources.

        No try/except around the write itself: save_paper_metadata is
        best-effort and already swallows+warns internally
        (output/metadata.py). Assembly errors are programming bugs and
        should fail fast.
        """
        assert self._parsed is not None
        base_id = strip_version(self._query.arxiv_id)
        paper_meta = dict(self._api_metadata)
        if not paper_meta.get("title") and self._parsed.title:
            paper_meta["title"] = self._parsed.title
        if not paper_meta.get("summary") and self._parsed.abstract:
            paper_meta["summary"] = self._parsed.abstract
        if self._parsed.authors:
            html_affil_map: dict[str, list[str]] = {}
            for a in self._parsed.authors:
                html_affil_map[a.name.lower().strip()] = a.affiliations
            if paper_meta.get("authors"):
                for pa in paper_meta["authors"]:
                    if isinstance(pa, dict) and "name" in pa and not pa.get("affiliations"):
                        affs = html_affil_map.get(pa["name"].lower().strip(), [])
                        if affs:
                            pa["affiliations"] = affs
            else:
                paper_meta["authors"] = [
                    {"name": a.name, "affiliations": a.affiliations} for a in self._parsed.authors if a.name
                ]
        paper_meta = fill_arxiv_metadata_defaults(paper_meta, base_id)
        merge_tex_affiliations_if_configured(paper_meta, self._tex_source_info)
        # Last: promote OpenAlex-profile affiliations only for authors the
        # per-paper sources (HTML/TeX) left without any affiliation.
        from arxiv2md_beta.network.author_enrichment import apply_openalex_affiliation_gap_fill

        apply_openalex_affiliation_gap_fill(paper_meta)
        return paper_meta

    async def _reap_tex_task(self, tex_task: asyncio.Task | None) -> None:
        """Cancel and await an in-flight TeX download.

        A leaked task keeps its full retry cycle running (occupying rate-limit
        slots in batch mode) and later surfaces as "Task exception was never
        retrieved" (audit4 A1). Reaping on every exception path — including
        cancellation — also avoids "Task was destroyed but it is pending"
        noise (audit5 G3-7).
        """
        if tex_task is None or tex_task.done():
            return
        tex_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await tex_task


# ── Helper functions (moved from convert.py) ─────────────────────────
