"""Tests for abs HTML author parsing, OpenAlex merge, and paper.yml author fields."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from arxiv2md_beta.network.arxiv_abs_html import parse_abs_page_for_authors
from arxiv2md_beta.network.author_enrichment import (
    _merge_openalex_into_authors,
    apply_openalex_affiliation_gap_fill,
    clean_affiliation,
    dedupe_affiliation_strings,
)
from arxiv2md_beta.output.metadata.paper_yml import _metadata_to_paper_yml


def test_dedupe_affiliation_strings_drops_substrings() -> None:
    got = dedupe_affiliation_strings(
        [
            "Google (United States)",
            "Google Brain",
            "Google (United States), Mountain View, United States",
        ]
    )
    assert got == [
        "Google Brain",
        "Google (United States), Mountain View, United States",
    ]


def test_parse_abs_page_for_authors_names_and_meta_institution() -> None:
    html = """
    <html><body>
    <div class="authors">
      <a href="/search/...">Alice Example</a>
      <a href="/search/...">Bob Sample</a>
    </div>
    <div id="abs">
      <meta name="citation_author_institution" content="University of Test">
    </div>
    </body></html>
    """
    names, hints = parse_abs_page_for_authors(html)
    assert names == ["Alice Example", "Bob Sample"]
    assert "University of Test" in hints


def test_merge_openalex_into_authors_sets_affiliations_and_orcid() -> None:
    authors = [{"name": "Jane Doe"}]
    work = {
        "authorships": [
            {
                "author": {
                    "display_name": "Jane Doe",
                    "orcid": "https://orcid.org/0000-0002-1825-0097",
                },
                "institutions": [{"display_name": "OpenAlex Lab"}],
                "raw_affiliation_strings": ["Dept. of AI"],
            }
        ]
    }
    _merge_openalex_into_authors(authors, work)
    # OpenAlex affiliations are parked, never written directly — profile
    # inference is unreliable for the paper at hand.
    assert authors[0].get("affiliation") is None
    assert authors[0].get("affiliations") is None
    assert authors[0].get("orcid") == "0000-0002-1825-0097"
    # Gap-fill promotes them for authors without any affiliation.
    meta = {"authors": authors}
    assert apply_openalex_affiliation_gap_fill(meta) == 1
    assert "OpenAlex Lab" in authors[0]["affiliation"]
    # Canonical institution names win; raw strings are only a fallback.
    assert authors[0].get("affiliations") == ["OpenAlex Lab"]


def test_merge_openalex_does_not_conflate_same_surname_authors() -> None:
    """Two different authors sharing a surname must not share ORCID/affiliation.

    ``names_match`` used to return True on the shared last name alone, and the
    merge took the first matching authorship — both authors got that person's
    profile data, silently, in paper.yml.
    """
    authors = [{"name": "John Smith"}, {"name": "Jane Smith"}]
    work = {
        "authorships": [
            {
                "author": {"display_name": "John Smith", "orcid": "https://orcid.org/0000-0001-1111-1111"},
                "institutions": [{"display_name": "University A"}],
            },
            {
                "author": {"display_name": "Jane Smith", "orcid": "https://orcid.org/0000-0002-2222-2222"},
                "institutions": [{"display_name": "University B"}],
            },
        ]
    }
    _merge_openalex_into_authors(authors, work)
    assert authors[0]["orcid"] == "0000-0001-1111-1111"
    assert authors[1]["orcid"] == "0000-0002-2222-2222"
    assert authors[0]["_openalex_affiliations"] == ["University A"]
    assert authors[1]["_openalex_affiliations"] == ["University B"]


def test_names_match_requires_compatible_given_names() -> None:
    from arxiv2md_beta.utils.text import names_match

    assert names_match("John Smith", "John Smith")
    assert names_match("J. Smith", "John Smith")
    assert names_match("Alex Smith", "Alexander Smith")  # prefix
    assert names_match("Smith, John", "John Smith")
    assert names_match("Smith", "John Smith")  # one side has no given name
    assert not names_match("John Smith", "Jane Smith")
    assert not names_match("Wei Zhang", "Lei Zhang")
    assert not names_match("", "John Smith")


def test_openalex_gap_fill_never_overrides_paper_exact_affiliations() -> None:
    authors = [
        {"name": "Jane Doe", "affiliations": ["TeX University"]},
        {"name": "Bob Sample"},
    ]
    authors[0]["_openalex_affiliations"] = ["Stale Profile Employer"]
    authors[1]["_openalex_affiliations"] = ["Real Gap Filler"]
    meta = {"authors": authors}
    assert apply_openalex_affiliation_gap_fill(meta) == 1
    assert authors[0]["affiliations"] == ["TeX University"]
    assert authors[1]["affiliations"] == ["Real Gap Filler"]
    for au in authors:
        assert "_openalex_affiliations" not in au


def test_merge_openalex_cleans_raw_artifacts() -> None:
    """OpenAlex raw strings carry parser artifacts that must not reach paper.yml."""
    authors = [{"name": "Alice A"}, {"name": "Bob B"}, {"name": "Celine C"}]
    work = {
        "authorships": [
            {
                "author": {"display_name": "Alice A"},
                "institutions": [],
                "raw_affiliation_strings": ["Affiliation: Affiliation: Jagiellonian University"],
            },
            {
                "author": {"display_name": "Bob B"},
                "institutions": [],
                "raw_affiliation_strings": ["Google Inc., Mountain View, CA#TAB#"],
            },
            {
                "author": {"display_name": "Celine C"},
                "institutions": [],
                "raw_affiliation_strings": ["Montr\\'eal Institute for Learning Algorithms"],
            },
        ]
    }
    _merge_openalex_into_authors(authors, work)
    meta = {"authors": authors}
    apply_openalex_affiliation_gap_fill(meta)
    assert authors[0]["affiliations"] == ["Jagiellonian University"]
    assert authors[1]["affiliations"] == ["Google Inc., Mountain View, CA"]
    assert "#TAB#" not in authors[1]["affiliation"]
    assert authors[2]["affiliations"] == ["Montréal Institute for Learning Algorithms"]


def test_merge_openalex_prefers_institutions_over_raw() -> None:
    authors = [{"name": "Jane Doe"}]
    work = {
        "authorships": [
            {
                "author": {"display_name": "Jane Doe"},
                "institutions": [{"display_name": "Stanford University"}],
                "raw_affiliation_strings": ["Affiliation: Dept. of CS, Stanford"],
            }
        ]
    }
    _merge_openalex_into_authors(authors, work)
    meta = {"authors": authors}
    apply_openalex_affiliation_gap_fill(meta)
    assert authors[0]["affiliations"] == ["Stanford University"]
    assert "Affiliation:" not in authors[0]["affiliation"]


def test_clean_affiliation_stacks_and_accents() -> None:
    assert clean_affiliation("Affiliation: Affiliation: X") == "X"
    assert clean_affiliation("Google Inc., Mountain View, CA#TAB#") == "Google Inc., Mountain View, CA"
    assert clean_affiliation("Montr\\'eal Institute") == "Montréal Institute"
    assert clean_affiliation('Universit\\"at Berlin') == "Universität Berlin"
    assert clean_affiliation("Alessandro Betti \\at DINFO") == "Alessandro Betti at DINFO"
    assert clean_affiliation(None) == ""
    assert clean_affiliation("") == ""


@pytest.mark.asyncio
async def test_enrich_authors_openalex_sets_metadata_work_id() -> None:
    from arxiv2md_beta.network.author_enrichment import enrich_authors_with_abs_html_and_openalex

    meta = {
        "authors": [{"name": "Jane Doe"}],
    }
    work = {
        "id": "https://w.openalex.org/W123",
        "authorships": [
            {
                "author": {"display_name": "Jane Doe"},
                "institutions": [{"display_name": "Inst X"}],
            }
        ],
    }
    with (
        patch(
            "arxiv2md_beta.network.author_enrichment.fetch_abs_html",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "arxiv2md_beta.network.author_enrichment.fetch_openalex_work_for_arxiv",
            new_callable=AsyncMock,
            return_value=work,
        ),
    ):
        out = await enrich_authors_with_abs_html_and_openalex(meta, "2301.00001")
    assert out["openalex_work_id"] == "https://w.openalex.org/W123"
    # Affiliations are parked for later gap-fill, not written here.
    assert out["authors"][0]["_openalex_affiliations"] == ["Inst X"]


def test_metadata_to_paper_yml_includes_affiliations_and_openalex() -> None:
    md = {
        "arxiv_id": "1706.03762",
        "title": "Attention",
        "year": 2017,
        "published": "2017-06-12T00:00:00Z",
        "authors": [
            {
                "name": "A",
                "affiliation": "Google",
                "affiliations": ["Google", "Brain"],
                "orcid": "0000-0001-2345-6789",
            }
        ],
        "openalex_work_id": "https://openalex.org/W123",
    }
    yml = _metadata_to_paper_yml(md)
    assert yml["paper"]["identifiers"]["openalex_work"] == "https://openalex.org/W123"
    au0 = yml["paper"]["authors"][0]
    assert au0["affiliations"] == ["Google", "Brain"]
    assert "affiliation" not in au0
    assert au0["orcid"] == "0000-0001-2345-6789"


def test_metadata_to_paper_yml_affiliation_string_when_no_list() -> None:
    """v2 normalizes a legacy scalar affiliation into the list form."""
    md = {
        "arxiv_id": "1234.5678",
        "title": "T",
        "year": 2020,
        "published": "2020-01-01T00:00:00Z",
        "authors": [{"name": "Only Str", "affiliation": "MIT"}],
    }
    yml = _metadata_to_paper_yml(md)
    assert yml["paper"]["authors"][0] == {"name": "Only Str", "affiliations": ["MIT"]}
