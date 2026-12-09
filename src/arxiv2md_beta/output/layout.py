"""Output directory layout and sanitized basenames for papers (no CLI)."""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from pathlib import Path

from loguru import logger

from arxiv2md_beta.config import get_settings
from arxiv2md_beta.config.schema import AppSettings

# Schemes that emit fixed internal filenames (paper.md, References.md,
# Appendix.md, <dir>.pdf) instead of stem-prefixed ones. Single source of
# truth for both directory layout and file finalization.
FIXED_INTERNAL_SCHEMES = frozenset({"paper-pipeline", "arxiv-ym"})

# Written only after every artifact of a conversion has landed; the
# idempotency scan requires it (see find_completed_output_dir).
COMPLETION_SENTINEL_FILENAME = ".arxiv2md-complete"


def determine_output_dir(output: str | None, settings: AppSettings | None = None) -> Path:
    """Resolve base output directory from CLI string or config default.

    ``~`` is expanded explicitly: Typer passes the raw string through, so a
    quoted ``-o "~/papers"`` (or a path coming from a batch file / the
    ``cli_defaults.output_dir`` setting) would otherwise create a literal
    ``~`` directory relative to the cwd.
    """
    s = settings or get_settings()
    if output and output.strip():
        return Path(output).expanduser()
    if output is not None:
        # "" or "  " fell back to the default completely silently — almost
        # always a quoting mistake in a batch file or config (audit5 R-9).
        logger.warning(f"Empty output directory value ({output!r}); using the configured default instead")
    return Path(s.cli_defaults.output_dir).expanduser()


def _sanitize_for_filesystem(s: str, max_length: int = 220) -> str:
    """Sanitize a string for use in file/directory names (alphanumeric, hyphen, underscore only).

    *max_length* counts UTF-8 **bytes**, not characters: filesystem limit is
    255 bytes, and CJK titles pack 3 bytes per character — the old
    character-count truncation produced ~660-byte CJK directory names and
    crashed mkdir with ``ENAMETOOLONG`` after the whole conversion had run
    (audit4 S5.1).
    """
    if not s:
        return ""
    safe = "".join(c if c.isalnum() or c in (" ", "-", "_") else "" for c in s)
    safe = safe.strip().replace(" ", "-")
    while "--" in safe:
        safe = safe.replace("--", "-")
    safe = safe.strip("-")
    encoded = safe.encode("utf-8")
    if len(encoded) > max_length:
        # Cut on the byte boundary, then drop a trailing partial character.
        truncated = encoded[:max_length].decode("utf-8", errors="ignore")
        last_hyphen = truncated.rfind("-")
        safe = truncated[:last_hyphen] if last_hyphen > len(truncated) * 0.8 else truncated
    return safe


def sanitize_title_for_filesystem(title: str, max_length: int = 220, *, settings: AppSettings | None = None) -> str:
    """Sanitize title for use in file/directory names."""
    s = settings or get_settings()
    unknown = s.output_naming.default_unknown_title
    if not title:
        return unknown
    return _sanitize_for_filesystem(title, max_length)


def _compose_basename(
    scheme: str,
    date_str: str,
    safe_source: str,
    safe_short: str,
    safe_title: str,
) -> str:
    """Join the 3-4 segments in the order the naming scheme dictates."""
    if scheme == "paper-pipeline":
        if safe_short:
            return f"{safe_source}-{date_str}-{safe_short}-{safe_title}"
        return f"{safe_source}-{date_str}-{safe_title}"
    # classic and arxiv-ym share the same segment order: [date]-[source]-[short]-[title]
    if safe_short:
        return f"{date_str}-{safe_source}-{safe_short}-{safe_title}"
    return f"{date_str}-{safe_source}-{safe_title}"


def _date_segment(
    scheme: str,
    submission_date: str | None,
    *,
    fallback: str,
) -> str:
    """Render the date segment per scheme.

    classic / paper-pipeline use the full YYYYMMDD submission date.
    arxiv-ym truncates it to YYYYMM (e.g. 20260603 -> 202606) so the prefix
    encodes the arXiv id's year-month.
    """
    if scheme == "arxiv-ym" and submission_date and len(submission_date) == 8 and submission_date.isdigit():
        return submission_date[:6]
    return submission_date if submission_date else fallback


def build_output_basename(
    submission_date: str | None,
    title: str | None,
    source: str = "Arxiv",
    short: str | None = None,
    *,
    max_title_length: int | None = None,
    max_basename_length: int | None = None,
    naming_scheme: str | None = None,
    settings: AppSettings | None = None,
) -> str:
    """Build output basename for directory and files.

    classic:        [Date]-[Source]-[Short]-[Paper Name]   (Date = full YYYYMMDD)
    paper-pipeline: [Source]-[Date]-[Short]-[Paper Name]   (Date = full YYYYMMDD)
    arxiv-ym:       [YYYYMM]-[Source]-[Short]-[Paper Name] (YYYYMM, e.g. 202606)
    """
    s = settings or get_settings()
    on = s.output_naming
    scheme = naming_scheme if naming_scheme is not None else on.naming_scheme
    max_title_length = max_title_length if max_title_length is not None else on.max_title_length
    max_basename_length = max_basename_length if max_basename_length is not None else on.max_basename_length

    date_str = _date_segment(scheme, submission_date, fallback=on.default_unknown_title)
    src_max = on.sanitize_source_max_length
    short_max = on.sanitize_short_max_length
    safe_source = _sanitize_for_filesystem(source, max_length=src_max) or s.cli_defaults.source
    safe_short = _sanitize_for_filesystem(short, max_length=short_max) if short else ""
    safe_title = sanitize_title_for_filesystem(
        title or on.default_unknown_title, max_length=max_title_length, settings=s
    )
    if not safe_title:
        # Emoji/punctuation-only titles sanitize to "": the composed name was
        # "202606-Arxiv-" (trailing hyphen) instead of a usable placeholder.
        safe_title = sanitize_title_for_filesystem(on.default_unknown_title, settings=s)

    basename = _compose_basename(scheme, date_str, safe_source, safe_short, safe_title)

    # audit6 B6: compare in UTF-8 **bytes**, matching _sanitize_for_filesystem's
    # byte-based truncation and the filesystem's 255-byte limit. The old
    # character-count check let a CJK title (3 bytes/char) pass while the
    # composed name exceeded the byte budget → mkdir ENAMETOOLONG.
    if len(basename.encode("utf-8")) > max_basename_length:
        # Fixed (non-title) prefix; shrink the title to fit max_basename_length.
        if safe_short:
            fixed_part = (
                f"{safe_source}-{date_str}-{safe_short}-"
                if scheme == "paper-pipeline"
                else f"{date_str}-{safe_source}-{safe_short}-"
            )
        else:
            fixed_part = f"{safe_source}-{date_str}-" if scheme == "paper-pipeline" else f"{date_str}-{safe_source}-"
        max_title_in_basename = max(1, max_basename_length - len(fixed_part.encode("utf-8")))
        if len(safe_title.encode("utf-8")) > max_title_in_basename:
            safe_title = sanitize_title_for_filesystem(
                title or on.default_unknown_title,
                max_length=max_title_in_basename,
                settings=s,
            )
        basename = _compose_basename(scheme, date_str, safe_source, safe_short, safe_title)

    return basename


def create_paper_output_dir(
    base_output_dir: Path,
    submission_date: str | None,
    title: str | None,
    source: str = "Arxiv",
    short: str | None = None,
    *,
    settings: AppSettings | None = None,
    identity: str | None = None,
    naming_scheme: str | None = None,
) -> Path:
    """Create output directory for paper with the configured naming scheme.

    ``naming_scheme`` must come from the caller's resolved params: the CLI flag
    used to reach only the *file* naming inside persistence, so
    ``--naming-scheme classic`` still produced an ``arxiv-ym`` directory
    (silently ignoring the flag for the most visible artifact).
    """
    s = settings or get_settings()
    dir_name = build_output_basename(submission_date, title, source, short, settings=s, naming_scheme=naming_scheme)
    return _claim_paper_output_dir(base_output_dir, dir_name, identity)


def _claim_paper_output_dir(base_output_dir: Path, dir_name: str, identity: str | None) -> Path:
    """Claim a paper directory via exclusive marker creation.

    Concurrent conversions whose names sanitize to the same directory name
    (e.g. the same paper's v1 and v2 — distinct identities by design) must
    not share a directory. The marker is created with ``O_EXCL`` semantics:
    the winner keeps the plain name, the loser retries under a deterministic
    collision suffix instead of overwriting the winner's outputs. Re-running
    the same identity reuses its directory (idempotency contract).
    """
    candidate_name = dir_name
    for _ in range(4):
        output_dir = base_output_dir / candidate_name
        output_dir.mkdir(parents=True, exist_ok=True)
        marker = output_dir / ".arxiv2md-paper"
        if identity is None:
            return output_dir
        if _claim_marker(marker, identity):
            return output_dir
        existing = marker.read_text(encoding="utf-8", errors="replace").strip()
        if existing in ("", identity):
            # Empty marker: legacy debris from an older tool version (the
            # claim below is atomic, so it can no longer be a live writer's
            # half-written state) — adopt it and record our identity.
            if not existing:
                marker.write_text(identity + "\n", encoding="utf-8")
            return output_dir
        candidate_name = f"{dir_name}-{_stable_collision_suffix(f'{identity}:{candidate_name}')}"
    # Every candidate occupied by other papers — deterministic last resort.
    # Create it and record the marker like every other branch: returning a
    # bare path left an unclaimed directory that idempotency could not find.
    assert identity is not None  # narrowed by every loop path taken here
    last = base_output_dir / f"{dir_name}-{_stable_collision_suffix(identity)}"
    last.mkdir(parents=True, exist_ok=True)
    marker = last / ".arxiv2md-paper"
    if not marker.exists():
        marker.write_text(identity + "\n", encoding="utf-8")
    return last


def _claim_marker(marker: Path, identity: str) -> bool:
    """Atomically create *marker* pre-filled with *identity* (exclusive).

    ``open("x")`` + ``write`` left a window where a concurrent claimant could
    read an empty marker and adopt a live writer's directory (observed as a
    flaky test under full-suite load). Hard-linking a fully written temp file
    is an exclusive, atomic create, so a reader either sees no marker or the
    complete identity — never a half-written one.
    """
    tmp = marker.with_name(f"{marker.name}.{uuid.uuid4().hex}.part")
    tmp.write_text(identity + "\n", encoding="utf-8")
    try:
        os.link(tmp, marker)
        return True
    except FileExistsError:
        return False
    except OSError:
        # FAT/exFAT and some network mounts don't support hard links; fall
        # back to exclusive create (open "x") — a slightly wider race window
        # for a reader, but no longer a hard conversion failure (audit5 G3-3).
        try:
            with open(marker, "x", encoding="utf-8") as f:
                f.write(identity + "\n")
            return True
        except FileExistsError:
            return False
    finally:
        tmp.unlink(missing_ok=True)


def _stable_collision_suffix(identity: str) -> str:
    """Generate a deterministic short suffix for an occupied output name."""
    import hashlib

    return hashlib.sha256(identity.encode()).hexdigest()[:8]


def identity_for_arxiv_id(arxiv_id: str) -> str:
    """Canonical identity written to ``.arxiv2md-paper`` for arXiv inputs.

    Must stay in sync with the ``identity=`` values passed at the ingestion
    call sites (orchestrator / latex / local / local_html) — the idempotency
    pre-check matches against exactly these strings.
    """
    return arxiv_id


def identity_for_local_path(path) -> str:
    """Canonical identity for local HTML/archive inputs (resolved path)."""
    return str(Path(path).resolve())


def find_completed_output_dir(base_output_dir: Path, identity: str) -> Path | None:
    """Return the output directory where ``identity`` was already converted.

    A directory counts as completed when its ``.arxiv2md-paper`` marker exists
    and matches ``identity`` exactly, its ``.arxiv2md-complete`` sentinel is
    present, and the directory contains at least one non-empty ``.md`` file.
    The sentinel is written only after every artifact (main Markdown, sidecars,
    manifest) has landed: without it a crash between the main file and the
    sidecars was indistinguishable from success and the conversion was never
    retried. Directories without a marker are never adopted — an unrelated
    directory that happens to contain Markdown must not swallow a conversion.
    A legacy *empty* marker is likewise never a completion match: treating it
    as a wildcard would make one leftover debris directory skip every future
    conversion of any paper. Empty markers are only adopted at claim time
    (:func:`_claim_paper_output_dir`), under the same directory name. Returns
    None otherwise.

    Used by the convert runner to skip re-ingestion (resume / idempotency);
    ``--force`` bypasses the check.
    """
    if not base_output_dir.exists():
        return None
    for entry in base_output_dir.iterdir():
        if not entry.is_dir():
            continue
        marker = entry / ".arxiv2md-paper"
        if not marker.exists():
            continue
        existing = marker.read_text(encoding="utf-8", errors="replace").strip()
        if existing != identity:
            continue
        if _is_completed(entry):
            return entry
    return None


def _is_completed(directory: Path) -> bool:
    """Shared completion predicate for the single-dir and batch-index scans."""
    return (directory / COMPLETION_SENTINEL_FILENAME).exists() and _has_nonempty_markdown(directory)


def write_completion_sentinel(output_dir: Path) -> Path:
    """Mark *output_dir* as fully persisted.

    Called only after every artifact (main Markdown, sidecars, manifest,
    structured export) has landed; :func:`find_completed_output_dir` treats a
    directory without it as incomplete, so a crash mid-persist is retried
    instead of silently skipped. Existence is the signal, hence empty content.
    """
    sentinel = output_dir / COMPLETION_SENTINEL_FILENAME
    sentinel.write_text("", encoding="utf-8")
    return sentinel


def _has_nonempty_markdown(directory: Path) -> bool:
    """True when ``directory`` contains at least one ``.md`` file with size > 0.

    ``.part`` residues are ignored: they are the in-flight siblings of atomic
    writes, so a torn transfer must never satisfy the idempotency check.
    """
    try:
        return any(
            p.is_file() and p.suffix.lower() == ".md" and not p.name.endswith(".part") and p.stat().st_size > 0
            for p in directory.iterdir()
        )
    except OSError:
        return False


@dataclass(frozen=True)
class CompletedIdentityIndex:
    """identity → completed output directory, from ONE scan of the base dir.

    Batch used to walk every sibling directory per row — twice (the batch
    pre-check plus the authoritative check inside ``run_convert_flow``) —
    O(n²) stat calls at n=1000. The index is built once at batch start and
    shared by both. Lookup semantics mirror :func:`find_completed_output_dir`:
    only directories whose ``.arxiv2md-paper`` marker matches the identity
    exactly count (legacy empty markers match nothing — see there).
    """

    by_identity: dict[str, Path]

    @classmethod
    def build(cls, base_output_dir: Path) -> CompletedIdentityIndex:
        by_identity: dict[str, Path] = {}
        if base_output_dir.exists():
            for entry in base_output_dir.iterdir():
                if not entry.is_dir():
                    continue
                marker = entry / ".arxiv2md-paper"
                if not marker.exists():
                    continue
                existing = marker.read_text(encoding="utf-8", errors="replace").strip()
                if existing and existing not in by_identity and _is_completed(entry):
                    by_identity[existing] = entry
        return cls(by_identity)

    def lookup(self, identity: str) -> Path | None:
        """Completed directory for ``identity``, or None."""
        return self.by_identity.get(identity)
