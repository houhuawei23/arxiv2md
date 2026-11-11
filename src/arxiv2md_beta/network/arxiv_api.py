"""Fetch metadata from arXiv API."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime
from typing import Any, cast

from loguru import logger

from arxiv2md_beta.citations.formatter import clean_citation_key_token, extract_citation_surname
from arxiv2md_beta.network.retry import request_with_retries
from arxiv2md_beta.settings import get_settings
from arxiv2md_beta.utils.arxiv_ids import strip_version
from arxiv2md_beta.utils.html_attrs import attr_str


def submission_date_from_new_style_arxiv_id(arxiv_id: str) -> str | None:
    """Derive ``YYYYMMDD`` from new-style arXiv id ``YYMM.NNNNN`` (submission month, day 01).

    Used when the Atom API is unavailable (e.g. rate limit) so output dirs and ``paper.yml``
    still get a stable date. See https://arxiv.org/help/arxiv_identifier
    """
    base = strip_version(arxiv_id)
    m = re.match(r"^(\d{2})(\d{2})\.(\d{4,5})$", base)
    if not m:
        return None
    yy, mm = int(m.group(1)), int(m.group(2))
    if not (1 <= mm <= 12):
        return None
    year = 2000 + yy
    return f"{year:04d}{mm:02d}01"


def resolve_submission_date(
    *,
    api_date: str | None,
    html_date: str | None,
    arxiv_id: str,
) -> str | None:
    """Pick the submission date, preferring v1 semantics over page-render dates.

    Priority: Atom API ``published`` (the v1 date) → parsed HTML date →
    id-derived ``YYMM``. The HTML date is only trusted when its year-month
    agrees with the id's (pages can carry the *current version's* date after
    updates); on mismatch the id-derived date wins.
    """
    if api_date:
        return api_date
    id_date = submission_date_from_new_style_arxiv_id(arxiv_id)
    if html_date:
        if id_date and html_date[:6] != id_date[:6]:
            return id_date
        return html_date
    return id_date


def author_display_names_from_metadata(
    metadata: dict[str, str | list | dict | None],
) -> list[str]:
    """Return ordered author ``name`` strings from Atom API metadata (for summaries and sidecars).

    Prefer this over HTML/TeX-parsed author lists, which may mix in affiliation lines.
    """
    raw = metadata.get("authors")
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for a in raw:
        if isinstance(a, dict):
            n = (a.get("name") or "").strip()
            if n:
                out.append(n)
    return out


def fill_arxiv_metadata_defaults(
    metadata: dict[str, str | list | dict | None],
    base_id: str,
) -> dict[str, str | list | dict | None]:
    """Ensure ``arxiv_id``, ``submission_date`` / ``date`` / ``year`` from id when API omitted them."""
    out = dict(metadata)
    if not out.get("arxiv_id"):
        out["arxiv_id"] = base_id
    if not out.get("submission_date"):
        sd = submission_date_from_new_style_arxiv_id(base_id)
        if sd:
            out["submission_date"] = sd
            if not out.get("date"):
                out["date"] = f"{sd[:4]}-{sd[4:6]}-{sd[6:8]}"
            if not out.get("year"):
                out["year"] = sd[:4]
    if not out.get("bibtex") and out.get("title") and out.get("authors") and out.get("year") and out.get("arxiv_id"):
        y = out["year"]
        year_str = str(y) if y is not None else None
        if year_str:
            out["bibtex"] = _generate_bibtex(
                title=out.get("title"),
                authors=out["authors"],  # type: ignore[arg-type]
                year=year_str,
                arxiv_id=out.get("arxiv_id"),  # type: ignore[arg-type]
                primary_category=out.get("primary_category"),  # type: ignore[arg-type]
                abstract_url=out.get("abstract_url"),  # type: ignore[arg-type]
            )
    if not out.get("citation") and out.get("authors") and out.get("title"):
        out["citation"] = _generate_citation(
            authors=out["authors"],  # type: ignore[arg-type]
            year=str(out["year"]) if out.get("year") is not None else None,
            title=out.get("title"),
            arxiv_id=out.get("arxiv_id"),  # type: ignore[arg-type]
        )
    return out


async def _enrich_authors_and_refresh_citation(
    metadata: dict[str, str | list | dict | None],
    arxiv_id: str,
) -> dict[str, str | list | dict | None]:
    """Pull abs-page HTML + OpenAlex affiliations, then refresh BibTeX / citation strings."""
    from arxiv2md_beta.network.author_enrichment import enrich_authors_with_abs_html_and_openalex

    metadata = await enrich_authors_with_abs_html_and_openalex(metadata, arxiv_id)
    authors = metadata.get("authors")
    if not isinstance(authors, list) or not authors:
        return metadata
    if metadata.get("title") and metadata.get("year") and metadata.get("arxiv_id"):
        metadata["bibtex"] = _generate_bibtex(
            title=metadata.get("title"),
            authors=authors,
            year=str(metadata["year"]),
            arxiv_id=metadata.get("arxiv_id"),
            primary_category=metadata.get("primary_category"),
            abstract_url=metadata.get("abstract_url"),
        )
    if metadata.get("title"):
        metadata["citation"] = _generate_citation(
            authors=authors,
            year=str(metadata["year"]) if metadata.get("year") is not None else None,
            title=metadata.get("title"),
            arxiv_id=metadata.get("arxiv_id"),
        )
    return metadata


async def fetch_arxiv_metadata(arxiv_id: str) -> dict[str, str | list | dict | None]:
    """Fetch metadata from arXiv API and optionally enrich with Crossref API.

    The whole chain (retries + Crossref + abs-page/OpenAlex enrichment) runs
    under an overall wall-clock budget (``http.metadata_timeout_s``) so a slow
    chain cannot hold a batch concurrency slot indefinitely.

    Parameters
    ----------
    arxiv_id : str
        arXiv ID (e.g., "2501.11120" or "2501.11120v1")

    Returns:
    -------
    dict
        Metadata including title, authors, published date, etc., enriched with Crossref data if available
    """
    try:
        return await asyncio.wait_for(_fetch_arxiv_metadata_impl(arxiv_id), get_settings().http.metadata_timeout_s)
    except asyncio.TimeoutError:
        logger.warning(
            f"Metadata fetch for {arxiv_id} exceeded http.metadata_timeout_s; "
            "using id-derived date and HTML fallbacks where available"
        )
        return fill_arxiv_metadata_defaults(
            {
                "title": None,
                "published": None,
                "submission_date": None,
            },
            strip_version(arxiv_id),
        )


async def _fetch_arxiv_metadata_impl(arxiv_id: str) -> dict[str, str | list | dict | None]:
    base_id = strip_version(arxiv_id)

    s = get_settings()
    urls = s.urls
    api_url = urls.arxiv_api_query_template.format(base_id=base_id)

    headers = {"User-Agent": s.http.user_agent}

    # Shared best-effort retry loop: 2xx → response, 404 → None (expected for
    # unknown ids), retryable 429/5xx → backoff, other 4xx → None without
    # wasting retries. ``None`` falls through to the id-derived fallbacks.
    response = await request_with_retries(api_url, headers=headers, label=f"arxiv-api:{base_id}")

    if response is not None and response.is_success:
        arxiv_metadata = _parse_api_response(response.text)

        # Try to enrich with Crossref API if DOI is available
        doi = arxiv_metadata.get("doi")
        if doi:
            try:
                from arxiv2md_beta.network.crossref_api import (
                    fetch_crossref_metadata,
                    is_arxiv_doi,
                )

                # Skip arXiv DOIs
                if not is_arxiv_doi(cast("str", doi)):
                    crossref_metadata = await fetch_crossref_metadata(cast("str", doi))
                    if crossref_metadata:
                        # Merge metadata: arXiv as base, Crossref as supplement
                        merged = _merge_metadata(arxiv_metadata, crossref_metadata)
                        filled = fill_arxiv_metadata_defaults(merged, base_id)
                        return await _enrich_authors_and_refresh_citation(filled, arxiv_id)
            except (ValueError, TypeError) as e:
                # Crossref failure should not break the flow. Transport errors
                # are impossible here: every fetch below goes through
                # request_with_retries / its siblings, which return None on
                # transport failure instead of raising (network/retry.py), and
                # crossref_api already swallows its own parse errors.
                logger.debug(f"Failed to fetch Crossref metadata for DOI {doi}: {e}")

        filled = fill_arxiv_metadata_defaults(arxiv_metadata, base_id)
        return await _enrich_authors_and_refresh_citation(filled, arxiv_id)

    logger.warning(
        f"arXiv API metadata fetch failed for {base_id} after retries; "
        "using id-derived date and HTML fallbacks where available"
    )
    failed = fill_arxiv_metadata_defaults(
        {
            "title": None,
            "published": None,
            "submission_date": None,
        },
        base_id,
    )
    return await _enrich_authors_and_refresh_citation(failed, arxiv_id)


def _merge_metadata(arxiv_metadata: dict, crossref_metadata: dict) -> dict:
    """Merge arXiv and Crossref metadata, prioritizing Crossref for detailed fields.

    Parameters
    ----------
    arxiv_metadata : dict
        Metadata from arXiv API
    crossref_metadata : dict
        Metadata from Crossref API

    Returns:
    -------
    dict
        Merged metadata dictionary
    """
    merged = arxiv_metadata.copy()

    # Merge simple fields (prefer Crossref if available)
    for key in [
        "volume",
        "issue",
        "page",
        "publisher",
        "isbn",
        "issn",
        "container_title",
        "crossref_type",
    ]:
        if crossref_metadata.get(key):
            merged[key] = crossref_metadata[key]

    # Merge pages (prefer Crossref)
    if crossref_metadata.get("page"):
        merged["pages"] = crossref_metadata["page"]

    # Authors: prefer Crossref if available (more detailed); otherwise keep
    # the arXiv authors as-is.
    if crossref_metadata.get("crossref_authors"):
        merged["authors"] = crossref_metadata["crossref_authors"]

    # Funding information (only from Crossref)
    if crossref_metadata.get("funding"):
        merged["funding"] = crossref_metadata["funding"]

    # License information (only from Crossref)
    if crossref_metadata.get("license"):
        merged["license"] = crossref_metadata["license"]

    # Keywords: merge arXiv categories and Crossref subjects
    keywords = []
    if arxiv_metadata.get("categories"):
        keywords.extend(arxiv_metadata["categories"])
    if crossref_metadata.get("crossref_subjects"):
        keywords.extend(crossref_metadata["crossref_subjects"])
    # Remove duplicates while preserving order
    seen = set()
    unique_keywords = []
    for kw in keywords:
        kw_lower = str(kw).lower()
        if kw_lower not in seen:
            seen.add(kw_lower)
            unique_keywords.append(kw)
    if unique_keywords:
        merged["keywords_merged"] = unique_keywords

    # Publication name: prefer Crossref container-title, fallback to journal_ref parsing
    if crossref_metadata.get("container_title"):
        merged["publication_name"] = crossref_metadata["container_title"]
    elif arxiv_metadata.get("journal_ref"):
        # Try to extract journal name from journal_ref
        journal_ref = arxiv_metadata["journal_ref"]
        # Simple extraction: take first part before comma or parentheses
        parts = re.split(r"[,\(]", journal_ref)
        if parts:
            merged["publication_name"] = parts[0].strip()

    # Published dates: prefer Crossref if available
    if crossref_metadata.get("published_print_date"):
        merged["published_print_date"] = crossref_metadata["published_print_date"]
        merged["published_print_year"] = crossref_metadata.get("published_print_year")
    if crossref_metadata.get("published_online_date"):
        merged["published_online_date"] = crossref_metadata["published_online_date"]
        merged["published_online_year"] = crossref_metadata.get("published_online_year")

    return merged


def _parse_api_response(xml_content: str) -> dict[str, str | list | dict | None]:
    """Parse arXiv API XML response and extract comprehensive metadata."""
    entries = parse_api_entries(xml_content)
    if not entries:
        return {"title": None, "published": None, "submission_date": None}
    return entries[0]


_ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
}


def parse_api_entries(xml_content: str) -> list[dict[str, str | list | dict | None]]:
    """Parse every ``atom:entry`` in an arXiv API response.

    Shared by the metadata fetcher (single-ID lookup) and the ``search``
    command (multi-result queries). Returns one metadata dict per entry; an
    empty feed yields an empty list.
    """
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(xml_content)
    except ET.ParseError:
        return []
    entries = []
    for entry in root.findall("atom:entry", _ATOM_NS):
        parsed = _parse_entry(entry, _ATOM_NS)
        if parsed is not None:
            entries.append(parsed)
    return entries


def _parse_entry(entry: Any, ns: dict[str, str]) -> dict[str, str | list | dict | None] | None:
    """Parse a single Atom entry into a metadata dict (see parse_api_entries)."""
    try:
        # Extract title
        title_elem = entry.find("atom:title", ns)
        title = title_elem.text.strip() if title_elem is not None and title_elem.text else None

        # Extract summary/abstract
        summary_elem = entry.find("atom:summary", ns)
        summary = summary_elem.text.strip() if summary_elem is not None and summary_elem.text else None

        # Extract published date
        published_elem = entry.find("atom:published", ns)
        published = published_elem.text.strip() if published_elem is not None and published_elem.text else None

        # Extract updated date
        updated_elem = entry.find("atom:updated", ns)
        updated = updated_elem.text.strip() if updated_elem is not None and updated_elem.text else None

        # Format date as YYYYMMDD
        submission_date = None
        date_str = None
        year = None
        if published:
            try:
                # Parse ISO format: 2025-01-11T18:30:00Z
                dt = datetime.fromisoformat(published.replace("Z", "+00:00"))
                submission_date = dt.strftime("%Y%m%d")
                date_str = dt.strftime("%Y-%m-%d")
                year = dt.strftime("%Y")
            except ValueError:
                pass

        # Format updated date
        updated_date = None
        updated_year = None
        if updated:
            try:
                dt_updated = datetime.fromisoformat(updated.replace("Z", "+00:00"))
                updated_date = dt_updated.strftime("%Y-%m-%d")
                updated_year = dt_updated.strftime("%Y")
            except ValueError:
                pass

        # Extract arXiv ID from atom:id (e.g., http://arxiv.org/abs/2301.04104v2)
        arxiv_id_full = None
        arxiv_id = None
        id_elem = entry.find("atom:id", ns)
        if id_elem is not None and id_elem.text:
            arxiv_id_full = id_elem.text
            # Extract ID from URL: http://arxiv.org/abs/2301.04104v2 -> 2301.04104v2
            match = re.search(r"/(\d{4}\.\d{4,5}(?:v\d+)?)$", arxiv_id_full)
            if match:
                arxiv_id = match.group(1)

        # Extract authors
        authors = []
        author_elems = entry.findall("atom:author", ns)
        for author_elem in author_elems:
            name_elem = author_elem.find("atom:name", ns)
            affiliation_elem = author_elem.find("arxiv:affiliation", ns)
            author = {"name": name_elem.text.strip() if name_elem is not None and name_elem.text else None}
            if affiliation_elem is not None and affiliation_elem.text:
                author["affiliation"] = affiliation_elem.text.strip()
            authors.append(author)

        # Extract categories (subjects)
        categories = []
        category_elems = entry.findall("atom:category", ns)
        for cat_elem in category_elems:
            term = cat_elem.get("term")
            if term:
                categories.append(term)

        # Extract primary category
        primary_category_elem = entry.find("arxiv:primary_category", ns)
        primary_category = primary_category_elem.get("term") if primary_category_elem is not None else None

        # Extract comment
        comment_elem = entry.find("arxiv:comment", ns)
        comment = comment_elem.text.strip() if comment_elem is not None and comment_elem.text else None

        # Extract journal reference
        journal_ref_elem = entry.find("arxiv:journal_ref", ns)
        journal_ref = journal_ref_elem.text.strip() if journal_ref_elem is not None and journal_ref_elem.text else None

        # Extract DOI
        doi = None
        doi_elem = entry.find("arxiv:doi", ns)
        if doi_elem is not None and doi_elem.text:
            doi = doi_elem.text.strip()
        else:
            # Try to extract from links
            link_elems = entry.findall("atom:link", ns)
            for link_elem in link_elems:
                if link_elem.get("title") == "doi":
                    href = attr_str(link_elem, "href")  # type: ignore[arg-type]
                    # Extract DOI from URL like http://dx.doi.org/10.1529/biophysj.104.047340
                    match = re.search(r"doi\.org/(.+)", href)
                    if match:
                        doi = match.group(1)

        # Extract links
        abstract_url = None
        pdf_url = None
        link_elems = entry.findall("atom:link", ns)
        for link_elem in link_elems:
            rel = link_elem.get("rel")
            link_type = link_elem.get("type")
            link_title = link_elem.get("title")
            href = attr_str(link_elem, "href")  # type: ignore[arg-type]

            if rel == "alternate" and link_type == "text/html":
                abstract_url = href
            elif rel == "related" and link_title == "pdf":
                pdf_url = href

        # Generate BibTeX entry
        bibtex = _generate_bibtex(
            title=title,
            authors=authors,
            year=year,
            arxiv_id=arxiv_id,
            primary_category=primary_category,
            abstract_url=abstract_url,
        )

        # Generate citation
        citation = _generate_citation(
            authors=authors,
            year=year,
            title=title,
            arxiv_id=arxiv_id,
        )

        return {
            "title": title,
            "published": published,
            "updated": updated,
            "submission_date": submission_date,
            "date": date_str,
            "year": year,
            "updated_date": updated_date,
            "updated_year": updated_year,
            "arxiv_id": arxiv_id,
            "arxiv_id_full": arxiv_id_full,
            "summary": summary,
            "authors": authors,
            "categories": categories,
            "primary_category": primary_category,
            "comment": comment,
            "journal_ref": journal_ref,
            "doi": doi,
            "abstract_url": abstract_url,
            "pdf_url": pdf_url,
            "bibtex": bibtex,
            "citation": citation,
        }
    except (AttributeError, ValueError, TypeError, KeyError):
        return {"title": None, "published": None, "submission_date": None}


def _generate_bibtex(
    title: Any,
    authors: Any,
    year: Any,
    arxiv_id: Any,
    primary_category: Any,
    abstract_url: Any,
) -> str:
    """Generate BibTeX entry from metadata."""
    if not title or not authors or not year or not arxiv_id:
        return ""

    # Generate citation key from first author and year. The Atom feed can
    # carry ``{"name": None}`` — skip None names instead of TypeError-ing the
    # whole entry into the silent-fallback bucket.
    first_author = next((a.get("name") for a in authors if a.get("name")), "author")

    # Clean last name for citation key. Shares the surname extraction and the
    # Unicode-aware ([^\w]) cleanup with generate_citation_key in
    # citations/formatter.py: the old [^a-zA-Z] stripped "Müller" to "" and
    # collapsed the key to {year}{yymm}, which collides across papers
    # (audit5 G4-5); it also broke CJK names (audit5 R-14).
    last_name_clean = clean_citation_key_token(extract_citation_surname(first_author)).lower()
    if not last_name_clean:
        # Surname reduced to nothing usable (symbols only): a placeholder in
        # the surname slot keeps keys from degenerating to a bare year.
        last_name_clean = "ref"
    citation_key = f"{last_name_clean}{year}{arxiv_id.split('.')[0]}"

    # Format authors for BibTeX
    author_list = []
    for author in authors:
        name = author.get("name")
        if name:
            # Convert "First Last" to "Last, First" for BibTeX
            if "," not in name:
                parts = name.split()
                if len(parts) >= 2:
                    name = f"{parts[-1]}, {' '.join(parts[:-1])}"
            author_list.append(name)
    authors_str = " and ".join(author_list)

    # Format title (escape special characters)
    title_escaped = title.replace("{", "{{").replace("}", "}}")

    # Build BibTeX entry
    bibtex_lines = [
        f"@misc{{{citation_key},",
        f"  author = {{{authors_str}}},",
        f"  title = {{{title_escaped}}},",
        f"  year = {{{year}}},",
    ]

    if arxiv_id:
        # Remove version suffix for eprint
        base_id = strip_version(arxiv_id)
        bibtex_lines.append(f"  eprint = {{{base_id}}},")
        bibtex_lines.append("  archivePrefix = {arXiv},")

    if primary_category:
        bibtex_lines.append(f"  primaryClass = {{{primary_category}}},")

    if abstract_url:
        bibtex_lines.append(f"  url = {{{abstract_url}}},")

    bibtex_lines.append("}")

    return "\n".join(bibtex_lines)


def _generate_citation(
    authors: Any,
    year: Any,
    title: Any,
    arxiv_id: Any,
) -> str:
    """Generate short citation string."""
    if not authors or not title:
        return ""

    # Format authors. `or` (not a default arg): Atom feeds emit explicit
    # author name=null, which .get("name", "Unknown") happily returns —
    # rendering a literal "None et al." (audit4 P2).
    if len(authors) == 1:
        author_str = authors[0].get("name") or "Unknown"
    elif len(authors) == 2:
        author_str = f"{authors[0].get('name') or 'Unknown'} and {authors[1].get('name') or 'Unknown'}"
    else:
        author_str = f"{authors[0].get('name') or 'Unknown'} et al."

    # Truncate title if too long
    title_short = title
    if len(title) > 60:
        title_short = title[:57] + "..."

    # Build citation
    parts = [author_str]
    if year:
        parts.append(f"({year})")
    parts.append(f"{title_short}")
    if arxiv_id:
        parts.append(f"arXiv:{arxiv_id}")

    return ". ".join(parts) + "."
