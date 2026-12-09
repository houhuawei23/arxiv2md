"""Enrich author records with abs-page HTML and OpenAlex (affiliations, ORCID)."""

from __future__ import annotations

import asyncio
import re
import unicodedata
from typing import Any

import httpx
from loguru import logger

from arxiv2md_beta.config import get_settings
from arxiv2md_beta.network.arxiv_abs_html import parse_abs_page_for_authors
from arxiv2md_beta.network.openalex_api import fetch_openalex_work_for_arxiv
from arxiv2md_beta.network.retry import request_with_retries
from arxiv2md_beta.utils.arxiv_ids import strip_version
from arxiv2md_beta.utils.text import dedupe_affiliation_strings, names_match

# TeX accent sequences: \'e -> é (composed before escape-stripping)
_TEX_ACCENTS = {"'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303", "=": "\u0304", ".": "\u0307"}
_TEX_ACCENT_RE = re.compile(r"\\([\'`^\"~=.])\s*([a-zA-Z])")
_LATEX_ESC_RE = re.compile(r"\\(?=[\'\"`^~=&%$#_{}])")
_LATEX_AT_RE = re.compile(r"\\at\b\s*")


def clean_affiliation(s: str | None) -> str:
    r"""Normalise one affiliation string from upstream metadata sources.

    OpenAlex ``raw_affiliation_strings`` and abs-page hints regularly carry
    parser artifacts that must not leak into ``paper.yml``:
    ``#TAB#`` sentinels, stacked ``Affiliation:`` prefixes, TeX escapes
    (``Montr\'eal``), ``\at`` macros and stray backslashes.
    """
    if not s:
        return ""
    s = str(s).replace("#TAB#", " ")
    while True:
        s2 = re.sub(r"^\s*Affiliation:\s*", "", s, flags=re.I)
        if s2 == s:
            break
        s = s2
    s = _TEX_ACCENT_RE.sub(lambda m: unicodedata.normalize("NFC", m.group(2) + _TEX_ACCENTS[m.group(1)]), s)
    s = _LATEX_AT_RE.sub("at ", s)
    s = _LATEX_ESC_RE.sub("", s)
    s = s.replace("\\", "")
    return re.sub(r"\s+", " ", s).strip(" ,;")


def _orcid_id(url_or_id: str | None) -> str | None:
    if not url_or_id:
        return None
    s = url_or_id.strip()
    m = re.search(r"(\d{4}-\d{4}-\d{4}-\d{3}[0-9X])", s, re.I)
    return m.group(1) if m else None


# Private author key holding OpenAlex-sourced affiliations until the final
# reconciliation step (:func:`apply_openalex_affiliation_gap_fill`) runs.
# ``_metadata_to_paper_yml`` only emits known keys, so it never leaks into
# paper.yml even if reconciliation is not reached.
_OPENALEX_AFFILS_KEY = "_openalex_affiliations"


def _merge_openalex_into_authors(
    authors: list[dict[str, Any]],
    work: dict[str, Any],
) -> int:
    """Record OpenAlex institutions / ORCID onto ``authors`` (in place).

    Canonical ``institutions[].display_name`` values are preferred; cleaned
    ``raw_affiliation_strings`` are used only as a fallback when an authorship
    has no canonical institutions, so parser artifacts never reach ``paper.yml``.

    OpenAlex infers affiliations from the author's overall profile, which for
    fresh papers is frequently stale for the paper at hand (e.g. a former
    employer). The values are therefore parked under a private key and only
    promoted by :func:`apply_openalex_affiliation_gap_fill` for authors whose
    affiliation no per-paper source (HTML / TeX) filled.

    Returns:
    -------
    int
        Number of local authors matched to an OpenAlex authorship.
    """
    authorships = work.get("authorships") or []
    matched = 0
    for au in authors:
        name = (au.get("name") or "").strip()
        if not name:
            continue
        for ash in authorships:
            oa_name = ((ash.get("author") or {}).get("display_name") or "").strip()
            if not oa_name or not names_match(name, oa_name):
                continue
            insts = ash.get("institutions") or []
            inst_names = [
                clean_affiliation(i.get("display_name")) for i in insts if isinstance(i, dict) and i.get("display_name")
            ]
            inst_names = [x for x in dedupe_affiliation_strings(inst_names) if x][:5]
            raw = ash.get("raw_affiliation_strings") or []
            if isinstance(raw, str):
                raw = [raw]
            raw_clean = [x for x in dedupe_affiliation_strings([clean_affiliation(r) for r in raw]) if x][:3]
            # Canonical institution names win; raw strings only fill the gap.
            aff_parts = inst_names or raw_clean
            if aff_parts:
                au[_OPENALEX_AFFILS_KEY] = aff_parts
            oid = _orcid_id((ash.get("author") or {}).get("orcid"))
            if oid and not au.get("orcid"):
                au["orcid"] = oid
            matched += 1
            break
    return matched


def apply_openalex_affiliation_gap_fill(metadata: dict[str, Any]) -> int:
    """Promote recorded OpenAlex affiliations to authors still without any.

    Runs after every per-paper affiliation source (abs hints, HTML parse, TeX
    parse) has merged, so profile-inferred OpenAlex institutions never shadow
    paper-exact ones. Strips the private parking key either way. Returns the
    number of authors filled.
    """
    authors = metadata.get("authors")
    if not isinstance(authors, list):
        return 0
    filled = 0
    for au in authors:
        if not isinstance(au, dict):
            continue
        pending = au.pop(_OPENALEX_AFFILS_KEY, None)
        if not isinstance(pending, list) or not pending:
            continue
        if not au.get("affiliations") and not au.get("affiliation"):
            au["affiliations"] = [str(x) for x in pending if x]
            if au["affiliations"]:
                au["affiliation"] = "; ".join(au["affiliations"])
                filled += 1
    return filled


async def fetch_abs_html(base_id: str) -> str | None:
    """GET ``https://arxiv.org/abs/{base_id}`` (canonical abs page).

    Uses the shared best-effort retry loop (5xx / 429 / network errors retried
    with exponential backoff). Previously single-shot with a bare
    ``except Exception`` that swallowed programming errors as network failures.
    """
    s = get_settings()
    h = s.http
    r = await request_with_retries(
        s.urls.arxiv_abs_template.format(base_id=base_id),
        headers={"User-Agent": h.user_agent},
        timeout=httpx.Timeout(h.fetch_timeout_s),
        label=f"abs page {base_id}",
    )
    return r.text if r is not None else None


def _apply_abs_hints_to_authors(
    authors: list[dict[str, Any]],
    abs_names: list[str],
    hints: list[str],
) -> None:
    """If abs lists the same author count, attach shared hint strings (rare)."""
    if not hints or not authors:
        return
    # Single global hint (one institution line for all) — common in meta tags
    if len(hints) == 1 and not any(a.get("affiliation") for a in authors):
        for au in authors:
            au.setdefault("affiliation", hints[0])
    # Per-name count match (very rare)
    if len(abs_names) == len(authors) == len(hints):
        for au, h in zip(authors, hints, strict=False):
            if not au.get("affiliation"):
                au["affiliation"] = h


async def enrich_authors_with_abs_html_and_openalex(
    metadata: dict[str, Any],
    arxiv_id: str,
) -> dict[str, Any]:
    """Augment ``metadata['authors']`` using abs HTML, then OpenAlex.

    Order: (1) ``arxiv.org/abs/{id}`` HTML — author link order + optional ``citation_author_institution`` /
    affiliation-class hints; (2) OpenAlex work resolved via DataCite DOI ``10.48550/arXiv.{base_id}``
    — institutions, raw affiliation lines, ORCID.

    Safe no-op if requests fail or no extra data is found.
    """
    base_id = strip_version(arxiv_id)
    authors = metadata.get("authors")
    if not isinstance(authors, list) or not authors:
        return metadata

    logger.info(
        "Author enrichment [{}]: pipeline — (1) arXiv Atom API authors already loaded; "
        "(2) abs HTML; (3) OpenAlex (DOI 10.48550/arXiv.{})",
        base_id,
        base_id,
    )

    # abs page and OpenAlex are independent sources — fetch concurrently.
    html, work = await asyncio.gather(fetch_abs_html(base_id), fetch_openalex_work_for_arxiv(base_id))

    # 1) abs page
    if html:
        abs_names, hints = parse_abs_page_for_authors(html)
        _apply_abs_hints_to_authors(authors, abs_names, hints)
        hint_note = ""
        if hints:
            h0 = hints[0]
            hint_note = f"; first hint: {h0[:160]!r}" + ("…" if len(h0) > 160 else "")
        logger.info(
            "Author enrichment [{}]: abs HTML — parsed {} author link(s), {} affiliation hint(s){}",
            base_id,
            len(abs_names),
            len(hints),
            hint_note,
        )
        # Fill missing names only if API gave empty strings (shouldn't happen)
        if abs_names and len(abs_names) == len(authors):
            for au, n in zip(authors, abs_names, strict=False):
                if not (au.get("name") or "").strip():
                    au["name"] = n
    else:
        logger.info(
            "Author enrichment [{}]: abs HTML — not available (network or error); skipping hints",
            base_id,
        )

    # 2) OpenAlex (primary source for institutions for most arXiv DOIs)
    if work:
        n_matched = _merge_openalex_into_authors(authors, work)
        wid = work.get("id")
        if wid and not metadata.get("openalex_work_id"):
            metadata["openalex_work_id"] = wid
        logger.info(
            "Author enrichment [{}]: OpenAlex — work {}, authorships={}, "
            "matched {} local author(s) to OpenAlex records (affiliations/ORCID filled where available)",
            base_id,
            wid or "(no id)",
            len(work.get("authorships") or []),
            n_matched,
        )
    else:
        logger.info(
            "Author enrichment [{}]: OpenAlex — no work found for DOI 10.48550/arXiv.{} (404 or fetch failed); "
            "affiliations rely on arXiv API + abs hints only",
            base_id,
            base_id,
        )

    return metadata
