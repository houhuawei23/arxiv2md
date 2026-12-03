"""ConvertParams: shared by the CLI layer, runners and the ingestion orchestrator.

Lives at the package root (not under ``cli/``) so the ingestion layer does not
depend on the CLI layer for its parameter type.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from arxiv2md_beta.config import AppSettings
    from arxiv2md_beta.output.layout import CompletedIdentityIndex


@dataclass(frozen=True)
class ConvertParams:
    """Parameters for the ``convert`` and ``batch`` commands."""

    input_text: str
    parser: str
    output: str | None
    source: str
    short: str | None
    no_images: bool
    remove_refs: bool
    remove_inline_citations: bool
    section_filter_mode: str
    sections: str | None
    section: list[str] | None
    include_tree: bool
    emit_result_json: bool = False
    structured_output: str = "none"
    emit_graph_csv: bool = False
    no_cache: bool = False
    download_pdf: bool = True
    linked_citations: bool = False
    # CLI flag channels (Phase 3 parameter unification): these used to be
    # smuggled through set_settings() mutations of the process-global
    # singleton; they now travel on params. None = fall back to the
    # corresponding settings default at the consumer.
    include_anchors: bool | None = None  # None = settings.output.include_anchors
    naming_scheme: str | None = None  # None = settings.output_naming.naming_scheme
    fetch_metadata: bool | None = None  # None = settings.ingestion.fetch_arxiv_metadata; True/False = explicit override
    md_front_matter: bool | None = None  # None = settings.output.md_front_matter; True/False = explicit override
    # Explicit switch, NOT a settings.images.disable_tqdm mutation: consumers
    # receive it as disable_tqdm=<params.no_progress> arguments (None = fall
    # back to the settings default at the consumer).
    no_progress: bool = False
    concurrency: int | None = None  # maps process_images_async(max_concurrency=...)
    force: bool = False
    allow_stub: bool = False
    # Policy when the HTML rendering looks truncated: "warn" (default, log +
    # summary warning), "fallback" (auto re-convert from the TeX source), or
    # "ignore" (silent). HTML parser mode only.
    incomplete_html: str = "warn"
    # Plan-only mode (audit5 S8 F1): resolve mode/identity/idempotency and
    # report, but write no file and download nothing.
    dry_run: bool = False
    # Per-batch shared idempotency index (audit5 X1): one scan of the base
    # output dir replaces the per-row full-directory rescans. None = the
    # single-convert path scans on demand.
    completed_index: CompletedIdentityIndex | None = None
    # Injected settings (audit5 S8 F7): makes the flow embeddable without
    # mutating the process-global singleton. None = use get_settings().
    settings: AppSettings | None = None
