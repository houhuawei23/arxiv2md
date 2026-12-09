"""Shared text-matching helpers for the three author/affiliation parsers.

The HTML (``html/parser.py``), TeX (``latex/author_affiliations.py``) and
OpenAlex (``network/author_enrichment.py``) author heuristics all need name
matching and affiliation dedup; the helpers used to live in
``network/author_enrichment`` and were imported across module boundaries —
sometimes as private names, dragging a latex→network dependency along.
"""

from __future__ import annotations

import re
from pathlib import Path


def _norm_name(s: str) -> str:
    """Lowercase, dot-free, whitespace-normalized form of a personal name."""
    return " ".join(s.lower().replace(".", " ").split())


def _split_name(s: str) -> tuple[str, list[str]]:
    """Split a personal name into ``(last_name, given_tokens)``.

    Tolerates both ``"First Middle Last"`` and ``"Last, First Middle"``.
    """
    if "," in s:
        last, _, given = s.partition(",")
        return last.strip().lower(), _norm_name(given).split()
    parts = _norm_name(s).split()
    if not parts:
        return "", []
    return parts[-1], parts[:-1]


def names_match(a: str, b: str) -> bool:
    """Loose personal-name equality for merging author identities.

    Requires the last names to agree *and* the given names to be compatible:
    equal, one a prefix of the other ("John"/"Jonathan"), or an initial
    ("J." vs "John"). Surname-only matching is kept for either side when one
    side carries no given name at all, but two distinct given names ("John
    Smith" vs "Jane Smith") no longer merge — that used to hand both authors
    the same OpenAlex affiliations and ORCID.
    """
    if not a or not b:
        return False
    if _norm_name(a) == _norm_name(b):
        return True
    last_a, given_a = _split_name(a)
    last_b, given_b = _split_name(b)
    if not last_a or last_a != last_b:
        return False
    if not given_a or not given_b:
        return True
    ga, gb = given_a[0], given_b[0]
    if ga == gb:
        return True
    if len(ga) == 1 or len(gb) == 1:
        return ga[0] == gb[0]
    return ga.startswith(gb) or gb.startswith(ga)


def dedupe_strings(parts: list[str]) -> list[str]:
    """Remove case-insensitive duplicates, preserving order (verbatim entries)."""
    seen: set[str] = set()
    out: list[str] = []
    for p in parts:
        key = p.lower()
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def dedupe_affiliation_strings(parts: list[str]) -> list[str]:
    """Dedupe affiliations, dropping entries subsumed by a longer one.

    Strips entries, drops case-insensitive duplicates and drops strings
    subsumed by a longer one. Deliberately stronger than
    :func:`dedupe_strings`: affiliation lists regularly contain both "MIT"
    and "Massachusetts Institute of Technology, Cambridge, MA", and the
    shorter form adds nothing.
    """
    if not parts:
        return []
    seen: set[str] = set()
    uniq: list[str] = []
    for p in parts:
        p = str(p).strip()
        if not p:
            continue
        key = p.lower()
        if key in seen:
            continue
        seen.add(key)
        uniq.append(p)
    kept: list[str] = []
    for p in uniq:
        pl = p.lower()
        redundant = False
        for q in uniq:
            if p is q:
                continue
            ql = q.lower()
            if pl in ql and len(q) > len(p):
                redundant = True
                break
        if not redundant:
            kept.append(p)
    return kept


def find_matching_brace_end(text: str, open_brace_idx: int) -> int | None:
    """Index of the ``}`` closing the ``{`` at *open_brace_idx* (nesting-aware).

    Returns ``None`` when the index doesn't point at a ``{`` or the group is
    unterminated.
    """
    if open_brace_idx >= len(text) or text[open_brace_idx] != "{":
        return None
    depth = 0
    for i in range(open_brace_idx, len(text)):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
    return None


def macro_brace_group(text: str, j: int) -> tuple[int, int] | None:
    r"""``(open, close)`` indices of the ``{...}`` group following a macro name ending at *j*.

    Tolerates whitespace and one (nesting-aware) optional ``[..]`` group
    before the brace; ``None`` when the block is malformed/unterminated.
    Shared by the TeX block blanker (``latex/tex_source.py``) and the
    author/affiliation parsers (``latex/author_affiliations.py``), which all
    hand-rolled this scan.
    """
    n = len(text)
    while j < n and text[j] in " \t\r\n":
        j += 1
    if j < n and text[j] == "[":
        depth = 1
        j += 1
        while j < n and depth > 0:
            if text[j] == "[":
                depth += 1
            elif text[j] == "]":
                depth -= 1
            j += 1
        while j < n and text[j] in " \t\r\n":
            j += 1
    if j >= n or text[j] != "{":
        return None
    close = find_matching_brace_end(text, j)
    if close is None:
        return None
    return j, close


def macro_block_brace_end(text: str, j: int) -> int | None:
    r"""Index of the ``}`` closing a ``\\cmd [..] {..}`` block whose name ends at *j*.

    See :func:`macro_brace_group` for the scan rules; this returns only the
    closing index.
    """
    group = macro_brace_group(text, j)
    return None if group is None else group[1]


def group_after_group(text: str, open_brace_idx: int) -> tuple[int, int] | None:
    r"""``(open, close)`` of the ``{...}`` group following the group opened at *open_brace_idx*.

    Whitespace between the two groups is tolerated (``\icmlauthor{Name}{keys}``,
    ``\IEEEauthorblockN{...} \IEEEauthorblockA{...}``); ``None`` when either
    group is malformed/unterminated.
    """
    close = find_matching_brace_end(text, open_brace_idx)
    if close is None:
        return None
    return macro_brace_group(text, close + 1)


def extract_citation_surname(author: str) -> str:
    """Extract the surname from ``"First Last"`` or ``"Last, First"``.

    Shared by :func:`arxiv2md_beta.citations.formatter.generate_citation_key`
    and the Atom-feed BibTeX generator in ``network/arxiv_api.py`` so the two
    cannot drift. Returns ``""`` (never raises) when nothing usable is present.
    """
    if "," in author:
        return author.split(",")[0].strip()
    parts = author.split()
    return parts[-1] if parts else ""


def clean_citation_key_token(token: str) -> str:
    r"""Unicode-aware BibTeX key token cleanup (``re.sub(r"[^\w]", "", …)``).

    Deliberately ``[^\w]``, not the old ``[^a-zA-Z]``: the ASCII-only
    pattern stripped "Müller" to ``""`` and collapsed keys to
    ``{year}{yymm}``, which collides across papers (audit5 G4-5), and it
    also broke CJK names (audit5 R-14).
    """
    return re.sub(r"[^\w]", "", token)


def read_text_lossless(path: Path) -> str:
    """Read *path* without silently dropping characters.

    UTF-8 is the normal case; any other byte sequence falls back to
    latin-1, which maps every byte to a character. ``errors="ignore"``
    (the previous behavior at the TeX read sites) dropped non-UTF-8
    accents and CJK bytes entirely, changing the source text and, for
    TeX, the token stream handed to Pandoc.
    """
    data = path.read_bytes()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")
