"""Shared Markdown utilities used by both the IR orchestrator and the legacy formatter.

These helpers were previously private (``_``-prefixed) symbols living inside
``output/formatter.py`` and ``html/markdown.py``. The IR orchestrator imported
them across module boundaries, which coupled the new IR path to the legacy
formatter's internals. They now live here as public, dependency-light utilities.

Depends only on :mod:`schemas`, :mod:`settings`, ``re`` and ``tiktoken`` — a leaf
module with no circular-import surface.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from loguru import logger

from arxiv2md_beta.settings import get_settings

try:
    import tiktoken
except ImportError:  # pragma: no cover - optional dependency
    tiktoken = None  # type: ignore[assignment]

# ── tiktoken encoding cache ──────────────────────────────────────────────────

_tiktoken_encoding_cache: dict[str, Any] = {}
_tiktoken_encoding_lock = threading.Lock()
_TIKTOKEN_LOAD_TIMEOUT_S = 30.0


def _ensure_stable_tiktoken_cache() -> None:
    """Pin ``TIKTOKEN_CACHE_DIR`` under the app cache root (idempotent).

    tiktoken defaults to ``<tmpdir>/data-gym-cache``, which system tmp cleaners
    wipe — after that the next encoding load re-downloads a ~3.6 MB vocab from
    openaipublic.blob.core.windows.net with no timeout (tiktoken uses a bare
    ``requests.get``), which reads to the user as the CLI hanging forever. A
    stable cache dir means the vocab is fetched at most once per install.
    Vocab files already sitting in the default temp cache are migrated so no
    re-download is needed after this change.
    """
    if "TIKTOKEN_CACHE_DIR" in os.environ:
        return
    cache_dir = get_settings().resolved_cache_path() / "tiktoken"
    cache_dir.mkdir(parents=True, exist_ok=True)
    legacy_dir = Path(tempfile.gettempdir()) / "data-gym-cache"
    if legacy_dir.is_dir():
        for legacy_file in legacy_dir.iterdir():
            target = cache_dir / legacy_file.name
            if legacy_file.is_file() and not target.exists():
                # best-effort migration; worst case tiktoken re-downloads
                with contextlib.suppress(OSError):
                    target.write_bytes(legacy_file.read_bytes())
    os.environ["TIKTOKEN_CACHE_DIR"] = str(cache_dir)


def _get_cached_encoding(encoding_name: str) -> Any:
    """Return a cached tiktoken encoding, or None if tiktoken is unavailable.

    A failure to *load* the encoding (tiktoken downloads it on first use, so
    this fails offline) is logged once — the token half of the stub quality
    gate then silently passes, and users should know why (audit4 S5.1).

    The load runs on a daemon thread with a timeout: tiktoken's download has
    no timeout of its own, so a slow/unreachable vocab endpoint would otherwise
    block finalization indefinitely. On timeout the run degrades to the byte
    threshold while the download keeps going in the background, warming the
    stable cache for the next run.
    """
    with _tiktoken_encoding_lock:
        if encoding_name in _tiktoken_encoding_cache:
            return _tiktoken_encoding_cache[encoding_name]
        if tiktoken is None:
            return None
        _ensure_stable_tiktoken_cache()
        outcome: dict[str, Any] = {}

        def _load() -> None:
            try:
                outcome["encoding"] = tiktoken.get_encoding(encoding_name)
            except Exception as exc:  # noqa: BLE001 - tiktoken raises varied network/parse errors
                outcome["error"] = exc

        loader = threading.Thread(target=_load, name=f"tiktoken-load-{encoding_name}", daemon=True)
        loader.start()
        loader.join(_TIKTOKEN_LOAD_TIMEOUT_S)
        if loader.is_alive():
            logger.warning(
                f"tiktoken encoding {encoding_name!r} did not load within "
                f"{_TIKTOKEN_LOAD_TIMEOUT_S:.0f}s (vocab download from openaipublic "
                "is slow or blocked); token counting is disabled for this run "
                "(quality gate falls back to the byte threshold only). The "
                "download continues in the background and is cached for next runs."
            )
            _tiktoken_encoding_cache[encoding_name] = None
            return None
        if "error" in outcome:
            logger.warning(
                f"Could not load tiktoken encoding {encoding_name!r} ({outcome['error']}); "
                "token counting is disabled for this run (quality gate falls back to the byte threshold only)."
            )
            _tiktoken_encoding_cache[encoding_name] = None
            return None
        enc = outcome["encoding"]
        _tiktoken_encoding_cache[encoding_name] = enc
        return enc


# ── Section tree helpers ─────────────────────────────────────────────────────

# Annotated Any, not contracts.SectionNode: the only caller passes IR
# SectionIR nodes (casting via list[Any]), which structurally duck-type here.


def count_sections(sections: Iterable[Any]) -> int:
    """Count total sections in the tree (recursive)."""
    total = 0
    for section in sections:
        total += 1
        total += count_sections(section.children)
    return total


def create_sections_tree(sections: list[Any], indent: int = 0) -> str:
    """Render a section tree as indented text (one title per line)."""
    lines: list[str] = []
    for section in sections:
        lines.append(" " * (indent * 4) + section.title)
        if section.children:
            lines.append(create_sections_tree(section.children, indent + 1))
    return "\n".join(lines)


# ── Display-math simplification ──────────────────────────────────────────────
# The ``$$``-block simplification (raisebox unwrapping, inner ``$`` removal)
# moved to ``output.markdown.postprocess._simplify_display_math`` so the display-math
# rewrite happens in the single math pass instead of being split across
# ``format_markdown_output`` and ``clean_markdown_output``.


# ── Fenced-code protection ───────────────────────────────────────────────────
# Regex-based postprocessing rules must not rewrite the *contents* of code
# blocks (dollar amounts read as math, ``**Table 1**`` turned into a quote,
# blank lines collapsed inside a fence...). Callers wrap their rule passes in
# :func:`protect_fenced_code` / :func:`restore_protected_code`: fences are
# lifted out into a placeholder line and put back verbatim afterwards.

_FENCE_OPEN_RE = re.compile(r"( {0,7})(`{3,}|~{3,})")
_FENCED_PLACEHOLDER_RE = re.compile(r"^\x00FENCED_CODE_(\d+)\x00$", re.MULTILINE)


def protect_fenced_code(text: str) -> tuple[str, list[str]]:
    """Lift fenced code blocks out of *text*, leaving one placeholder line each.

    Returns ``(protected_text, saved_blocks)``; pass both to
    :func:`restore_protected_code` after the rule passes. Unclosed fences are
    safe: the whole tail is saved and restored verbatim.
    """
    saved: list[str] = []
    out: list[str] = []
    current: list[str] | None = None
    fence_char: str | None = None
    for line in text.split("\n"):
        if fence_char is None:
            m = _FENCE_OPEN_RE.match(line)
            if m:
                fence_char = m.group(2)[0]
                current = [line]
                saved.append("")  # slot for this block, filled on close
                out.append(f"\x00FENCED_CODE_{len(saved) - 1}\x00")
                continue
            out.append(line)
        else:
            assert current is not None  # fence open implies a block in progress
            current.append(line)
            # Concatenated (not an f-string): "{0,7}" is a regex quantifier;
            # inside an f-string it would be a format field, silently
            # breaking closing-fence detection.
            if re.match(r" {0,7}" + re.escape(fence_char) + r"{3,}\s*$", line):
                saved[-1] = "\n".join(current)
                current = None
                fence_char = None
    if current is not None:  # unclosed fence — restore the tail verbatim
        saved[-1] = "\n".join(current)
    return "\n".join(out), saved


def restore_protected_code(text: str, saved: list[str]) -> str:
    """Put fenced blocks saved by :func:`protect_fenced_code` back in place."""
    if not saved:
        return text
    return _FENCED_PLACEHOLDER_RE.sub(lambda m: saved[int(m.group(1))], text)


# ── Markdown output formatting ───────────────────────────────────────────────

_ANCHOR_TAG_NEWLINE_RE = re.compile(r'(<a id="[^"]+"></a>)\n(?!\n)(?!\s*$)')
_TABLE_CAPTION_RE = re.compile(r"\n\*\*(Table\s+\d+[^*]*)\*\*\s*\n(\|[^\n]*)")
_DUPLICATE_BULLET_RE = re.compile(r"(?m)^(\s*-\s+)[•·◦]\s+")


def format_markdown_output(markdown: str) -> str:
    """Apply formatting rules for anchor tags, table captions, and bullets.

    - Ensure newline after anchor tags (``<a id="..."></a>``) when followed by content.
    - Convert table captions ``**Table N: ...**`` to blockquote ``> Table N: ...``
      with a newline before the table.
    - Collapse duplicate bullet markers (e.g. ``- • item`` → ``- item``).

    Display-math simplification (``$$...$$``) lives in the single math pass
    (:func:`output.markdown.postprocess._clean_math_and_spacing`), which runs after
    this one in :func:`finalize_markdown`.

    Fenced code blocks are lifted out first: none of the rules may rewrite
    their contents.
    """
    if not markdown:
        return markdown

    markdown, saved_fences = protect_fenced_code(markdown)

    # 1. Ensure newline after anchor tags when followed immediately by non-blank content
    markdown = _ANCHOR_TAG_NEWLINE_RE.sub(r"\1\n\n", markdown)

    # 2. Table captions: **Table N: ...** before | -> > Table N: ... with newline before table
    markdown = _TABLE_CAPTION_RE.sub(r"\n\n> \1\n\n\2", markdown)

    # 3. Normalize duplicated bullet markers generated by source text (e.g., "- • item")
    markdown = _DUPLICATE_BULLET_RE.sub(r"\1", markdown)

    # Blank-line collapsing happens once, in finalize_markdown (the last
    # postprocess step) — no per-step collapse here.

    markdown = restore_protected_code(markdown, saved_fences)
    return markdown.strip()


# ── Token counting ───────────────────────────────────────────────────────────


def count_tokens(text: str) -> int | None:
    """Return the raw tiktoken token count, or None if unavailable.

    Unlike :func:`format_token_count` this returns a comparable integer, so
    callers can use it for threshold checks (e.g. the stub quality gate).
    """
    encoding = _get_cached_encoding(get_settings().output.tiktoken_encoding)
    if encoding is None:
        return None
    try:
        return len(encoding.encode(text, disallowed_special=()))
    except Exception:
        return None


def format_token_count(text: str) -> str | None:
    """Return a human-readable tiktoken token count, or None if unavailable."""
    total_tokens = count_tokens(text)
    if total_tokens is None:
        return None

    if total_tokens >= 1_000_000:
        return f"{total_tokens / 1_000_000:.1f}M"
    if total_tokens >= 1_000:
        return f"{total_tokens / 1_000:.1f}k"
    return str(total_tokens)
