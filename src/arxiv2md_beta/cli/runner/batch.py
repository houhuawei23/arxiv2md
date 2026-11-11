"""Batch command runner."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING

from arxiv2md_beta.cli.runner.convert import find_completed_for_input, run_convert_flow
from arxiv2md_beta.exceptions import Arxiv2mdError, PdfFallbackCompleted
from arxiv2md_beta.output.layout import CompletedIdentityIndex, determine_output_dir
from arxiv2md_beta.output.manifest import (
    BatchManifestRecorder,
    batch_entry_details_from_manifest,
)
from arxiv2md_beta.utils.logging_config import get_logger
from arxiv2md_beta.utils.timing import async_timed_operation

if TYPE_CHECKING:
    from arxiv2md_beta.params import ConvertParams

logger = get_logger()


class _NullRecorder:
    """--dry-run stand-in for :class:`BatchManifestRecorder`: records nowhere.

    Keeping the recorder interface means the per-row call sites stay
    identical between a real and a plan-only run — no flag checks scattered
    through ``run_one``.
    """

    async def arecord(self, **kwargs: object) -> None:  # noqa: ARG002 - interface parity
        return None

    def flush(self) -> None:
        return None


def merge_convert_params(template: ConvertParams, input_text: str) -> ConvertParams:
    """Build params for one batch line from a template.

    Uses :func:`dataclasses.replace` so every field of ``ConvertParams`` is
    carried over -- hand-listing fields previously dropped ``no_cache``,
    ``naming_scheme``, ``download_pdf`` and ``linked_citations`` in batch mode
    (silent feature loss).
    """
    return replace(template, input_text=input_text)


def template_for_workers(template: ConvertParams, worker_count: int) -> ConvertParams:
    """Batch template for a run with *worker_count* concurrent workers.

    Concurrent workers share one stderr console, and rich allows a single
    live display per console: overlapping download/image progress bars crash
    conversions with ``LiveError``, which the runner then records as bogus
    per-row errors (the same lines convert fine at concurrency 1). Progress
    is pure display, so any concurrency > 1 forces it off; single-worker
    batches keep the bar, and an explicit ``--no-progress`` is never undone.
    """
    if worker_count > 1 and not template.no_progress:
        return replace(template, no_progress=True)
    return template


def normalize_batch_line(line: str) -> str:
    """Canonical form of a batch line for duplicate detection.

    arXiv IDs/URLs normalize to their ID (version kept, so ``<id>`` and
    ``<id>v2`` are different conversions); local paths to their resolved
    string; anything unparsable falls back to the stripped line. Never raises.
    """
    from arxiv2md_beta.ingestion.query import parse_arxiv_input

    stripped = line.strip()
    try:
        return parse_arxiv_input(stripped).arxiv_id
    except Exception:
        try:
            from pathlib import Path

            p = Path(stripped)
            if p.exists():
                return str(p.resolve())
        except (OSError, ValueError):
            pass
    return stripped


def run_batch_sync(
    lines: list[str],
    *,
    params_template: ConvertParams,
    max_concurrency: int,
    continue_on_error: bool,
    delay_seconds: float,
) -> list[tuple[str, str | None, str | None, str]]:
    """Run batch convert in a fresh event loop."""
    from arxiv2md_beta.network.http import run_async

    return run_async(
        run_batch_flow(
            lines,
            params_template=params_template,
            max_concurrency=max_concurrency,
            continue_on_error=continue_on_error,
            delay_seconds=delay_seconds,
        )
    )


async def run_batch_flow(
    lines: list[str],
    *,
    params_template: ConvertParams,
    max_concurrency: int,
    continue_on_error: bool,
    delay_seconds: float,
) -> list[tuple[str, str | None, str | None, str]]:
    """Run ``convert`` for each non-empty line.

    Returns tuples ``(input_line, error_or_none, paper_output_dir_or_none,
    status)`` where status is one of ``"ok"``, ``"error"``, ``"skipped"``
    (comment/blank), ``"skip-done"`` (idempotency hit; resume) or
    ``"duplicate"``. Comment lines and blank lines yield
    ``(line, None, None, "skipped")``.
    """
    async with async_timed_operation("run_batch_flow"):
        worker_count = max(1, max_concurrency)
        # --fail-fast: stop scheduling new conversions after the first failure
        # (in-flight ones finish); conversions already admitted past the
        # semaphore complete normally.
        stop_event = asyncio.Event() if not continue_on_error else None

        # Duplicate detection up front: repeats never enter the queue and
        # never consume a concurrency slot. Normalization is best-effort and
        # must not introduce new failures.
        first_seen: dict[str, int] = {}
        duplicates: dict[int, str] = {}
        for index, line in enumerate(lines):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            key = normalize_batch_line(stripped)
            if key in first_seen:
                duplicates[index] = f"duplicate of line {first_seen[key] + 1}"
            else:
                first_seen[key] = index

        # Resume index: identities already converted under the base output dir
        # are skipped before ingestion. Built once and shared with the
        # authoritative check inside run_convert_flow (audit5 X1) instead of
        # two full-directory rescans per row.
        force = params_template.force
        template = template_for_workers(params_template, worker_count)
        base_output_dir = determine_output_dir(template.output, template.settings)
        if not force:
            built: CompletedIdentityIndex = await asyncio.to_thread(CompletedIdentityIndex.build, base_output_dir)
            template = replace(template, completed_index=built)
        # Offloaded: the prefill reads + parses the previous run's whole
        # manifest (sync IO) before the first worker even starts.
        if template.dry_run:
            recorder: BatchManifestRecorder | _NullRecorder = _NullRecorder()
        else:
            recorder = await asyncio.to_thread(BatchManifestRecorder, base_output_dir)
        # Stagger gate state (audit5 G3-6)
        start_gate = asyncio.Lock()
        next_slot = 0.0

        async def run_one(line: str, index: int) -> tuple[str, str | None, str | None, str]:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                return (line, None, None, "skipped")
            if index in duplicates:
                return (line, None, None, duplicates[index])
            if stop_event is not None and stop_event.is_set():
                # Distinct status: the row never ran, so it must not count as
                # a failure for the batch exit code (audit4 P2).
                return (stripped, "skipped: an earlier conversion failed", None, "not-run")
            merged = merge_convert_params(template, stripped)
            if not force:
                done = await asyncio.to_thread(find_completed_for_input, stripped, merged)
                if done is not None:
                    logger.info(f"Batch skip (already converted): {done}")
                    out_dir = str(done.resolve())
                    await recorder.arecord(
                        input_line=stripped,
                        status="skipped_done",
                        output_dir=out_dir,
                        **batch_entry_details_from_manifest(done),
                    )
                    return (stripped, None, out_dir, "skip-done")
            if stop_event is not None and stop_event.is_set():
                return (stripped, "skipped: an earlier conversion failed", None, "not-run")
            nonlocal next_slot

            if delay_seconds > 0 and not merged.dry_run:
                # Global next-slot gate: with per-task sleeps, j workers all
                # grabbed the first j lines and fired together at t=delay
                # (audit5 G3-6).
                async with start_gate:
                    loop_time = asyncio.get_running_loop().time()
                    wait = next_slot - loop_time
                    if wait > 0:
                        await asyncio.sleep(wait)
                        loop_time = asyncio.get_running_loop().time()
                    next_slot = max(next_slot, loop_time) + delay_seconds
            try:
                out = await run_convert_flow(merged)
                if merged.dry_run:
                    # Plan-only: _process_with already echoed the per-line
                    # plan; report a distinct status instead of recording a
                    # fake "ok" into the (skipped) manifest.
                    return (stripped, None, str(out.resolve()), "dry-run")
                out_dir = str(out.resolve())
                details = batch_entry_details_from_manifest(out)
                # The directory manifest is authoritative: a pdf_only or
                # allowed-stub product must not be recorded as "ok"
                # (audit5 G3-2).
                manifest_status = details.pop("manifest_status", None)
                record_status = manifest_status if manifest_status in ("pdf_only", "allowed_stub") else "ok"
                await recorder.arecord(
                    input_line=stripped,
                    status=record_status,
                    output_dir=out_dir,
                    **details,
                )
                return (stripped, None, out_dir, record_status)
            except PdfFallbackCompleted as exc:
                # Partial success: PDF ready, no Markdown. Not a hard failure.
                fb_dir = exc.paper_output_dir
                await recorder.arecord(
                    input_line=stripped,
                    status="pdf_fallback",
                    output_dir=fb_dir,
                    error=str(exc),
                )
                return (stripped, None, fb_dir, "pdf-fallback")
            except (Arxiv2mdError, OSError) as exc:
                if stop_event is not None:
                    stop_event.set()
                await recorder.arecord(input_line=stripped, status="error", error=str(exc))
                return (stripped, str(exc), None, "error")
            except Exception as exc:
                if stop_event is not None:
                    stop_event.set()
                await recorder.arecord(input_line=stripped, status="error", error=f"{type(exc).__name__}: {exc}")
                return (stripped, f"{type(exc).__name__}: {exc}", None, "error")

        queue: asyncio.Queue[tuple[int, str] | None] = asyncio.Queue(maxsize=worker_count)
        results: list[tuple[str, str | None, str | None, str] | None] = [None] * len(lines)

        async def worker() -> None:
            while True:
                item = await queue.get()
                try:
                    if item is None:
                        return
                    index, line = item
                    try:
                        results[index] = await run_one(line, index)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        # A crashing run_one must never kill the worker:
                        # dead workers stop draining the queue and deadlock
                        # queue.join() below.
                        results[index] = (line.strip(), f"{type(exc).__name__}: {exc}", None, "error")
                        if stop_event is not None:
                            stop_event.set()
                    except BaseException as exc:
                        # Worker-death class (KeyboardInterrupt, SystemExit):
                        # record the slot and stop this worker gracefully —
                        # an unhandled death left queued items unconsumed and
                        # hung queue.join() (audit5 G3-5).
                        results[index] = (line.strip(), f"{type(exc).__name__}: {exc}", None, "error")
                        if stop_event is not None:
                            stop_event.set()
                        return
                finally:
                    queue.task_done()

        workers = [asyncio.create_task(worker()) for _ in range(worker_count)]

        async def put_or_abandon(item: tuple[int, str] | None) -> bool:
            """Put *item* unless every worker is already dead.

            A worker killed by a BaseException stopped draining the queue, so
            a plain ``await queue.put`` could block forever once the bounded
            queue filled up (audit5 G3-5). Polling keeps the producer
            cancellable and detects dead workers.
            """
            while not all(w.done() for w in workers):
                try:
                    await asyncio.wait_for(queue.put(item), timeout=0.1)
                    return True
                except asyncio.TimeoutError:
                    continue
            return False

        for index, line in enumerate(lines):
            await put_or_abandon((index, line))
        for _ in workers:
            await put_or_abandon(None)
        await asyncio.gather(*workers, return_exceptions=True)
        # Explicit final flush: throttled writes mean the last entries may
        # still be memory-only when the run ends.
        await asyncio.to_thread(recorder.flush)
        while not queue.empty():
            item = queue.get_nowait()
            queue.task_done()
            if item is not None:
                index, line = item
                if results[index] is None:
                    results[index] = (line.strip(), "not-run: batch worker stopped", None, "error")
        # Every line keeps its slot: filtering Nones silently shifted the
        # position of every later result (audit5 G3-5).
        filled: list[tuple[str, str | None, str | None, str]] = []
        for index, line in enumerate(lines):
            result = results[index]
            if result is None:
                result = (line.strip(), "not-run: batch worker stopped", None, "error")
            filled.append(result)
        return filled
