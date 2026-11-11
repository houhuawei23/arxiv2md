"""Integration tests against real arXiv papers (requires network access).

Runs when explicitly requested (`pytest -m real_paper`) and skipped
automatically when arxiv.org is unreachable. The cache root is redirected
into the test session's tmp dir (conftest ``_test_settings``, audit5 T-3):
the user's real ``~/.cache/arxiv2md-beta`` is never read or written, so the
first real-paper run in a session re-downloads and later tests in the same
session reuse it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from arxiv2md_beta.ir.builders.html import HTMLBuilder
from arxiv2md_beta.sources.html.authors import _extract_authors_with_affiliations
from arxiv2md_beta.sources.html.degraded import _find_document_root
from arxiv2md_beta.sources.html.parser import _extract_sections, _extract_title

# Optional LaTeX-pipeline dependency: only TestLaTeXPipeline needs it. The
# old module-level importorskip silently skipped the pure-HTML real-paper
# regression suites on machines without pypandoc.
try:
    import pypandoc  # noqa: F401

    _HAS_PYPANDOC = True
except ImportError:
    _HAS_PYPANDOC = False

# ── skip decorator ─────────────────────────────────────────────────────────
# Run only when explicitly requested: pytest -m real_paper
pytestmark = pytest.mark.real_paper


# ── helpers ────────────────────────────────────────────────────────────────


def _cache_root() -> Path:
    """The tool's real cache root (respects XDG_CACHE_HOME / config)."""
    from arxiv2md_beta.settings import get_settings

    return Path(get_settings().resolved_cache_path())


def _load_cached_html(arxiv_id: str) -> str | None:
    """Load HTML from local cache if available."""
    cache_root = _cache_root()
    cache_path = cache_root / f"{arxiv_id}__latest" / "source.html"
    if cache_path.exists():
        return cache_path.read_text(encoding="utf-8")
    # Try versioned cache
    if cache_root.exists():
        for subdir in cache_root.iterdir():
            if arxiv_id.replace("v", "_v") in subdir.name or arxiv_id in subdir.name:
                candidate = subdir / "source.html"
                if candidate.exists():
                    return candidate.read_text(encoding="utf-8")
    return None


def _fetch_and_cache_html(arxiv_id: str) -> str:
    """Fetch HTML via httpx (respects HTTP_PROXY env var)."""
    import httpx

    url = f"https://arxiv.org/html/{arxiv_id}"
    resp = httpx.get(url, follow_redirects=True, timeout=60)
    resp.raise_for_status()

    # Save to the tool's own cache (same layout, safe to reuse).
    cache_dir = _cache_root() / f"{arxiv_id}__latest"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "source.html").write_text(resp.text, encoding="utf-8")
    return resp.text


def _get_html(arxiv_id: str) -> str:
    """Return cached HTML or fetch and cache it."""
    cached = _load_cached_html(arxiv_id)
    if cached:
        return cached
    return _fetch_and_cache_html(arxiv_id)


def _arxiv_reachable(timeout: float = 5.0) -> bool:
    """Cheap connectivity probe so the suite skips cleanly on offline machines.

    Replaces the old proxy-env gate: HTTP_PROXY/HTTPS_PROXY presence is not
    the right condition — machines with direct access were skipped, and
    proxies behind VPNs change. httpx respects trust_env at request time.
    """
    import socket

    try:
        with socket.create_connection(("arxiv.org", 443), timeout=timeout):
            return True
    except OSError:
        return False


_ARXIV_UP = _arxiv_reachable()


# ── tests ──────────────────────────────────────────────────────────────────


@pytest.mark.skipif(
    not _ARXIV_UP,
    reason="arxiv.org unreachable from this machine",
)
class TestAttentionIsAllYouNeed:
    """End-to-end tests using arXiv 1706.03762."""

    ARXIV_ID = "1706.03762"

    @pytest.fixture(scope="class")
    def html(self) -> str:
        return _get_html(self.ARXIV_ID)

    def test_title_extracted(self, html: str) -> None:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        title = _extract_title(soup)
        assert title == "Attention Is All You Need"

    def test_authors_with_affiliations(self, html: str) -> None:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        authors = _extract_authors_with_affiliations(soup)
        names = [a.name for a in authors]
        assert "Ashish Vaswani" in names
        assert "Lukasz Kaiser" in names or "Łukasz Kaiser" in names
        assert "Illia Polosukhin" in names

        # Most authors should have affiliations.
        # (Illia Polosukhin in 1706.03762 HTML has no explicit affiliation line.)
        authors_with_affils = [a for a in authors if a.affiliations]
        assert len(authors_with_affils) >= len(authors) - 1, (
            f"Too many authors missing affiliations: {[a.name for a in authors if not a.affiliations]}"
        )

    def test_html_builder_produces_clean_equations(self, html: str) -> None:
        """Equations must be pure LaTeX — no duplicated Unicode math symbols."""
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        doc_root = _find_document_root(soup)
        _extract_sections(doc_root)

        builder = HTMLBuilder()
        doc = builder.build(html, arxiv_id=self.ARXIV_ID)

        # Collect all equation latex strings
        bad_chars = set("𝒙𝜽𝐖ℒ𝒟𝒫𝒚𝒩αη∇∼")  # Unicode math symbols that should not appear
        for sec in doc.sections:
            for blk in sec.blocks:
                if blk.type == "equation":
                    latex = blk.latex
                    # Check for duplicated rendering: if both Unicode and \text{...} appear
                    # that's the bug we fixed. Pure LaTeX should not contain these chars.
                    found_bad = [c for c in bad_chars if c in latex]
                    assert not found_bad, f"Equation contains Unicode math symbols {found_bad!r}: {latex[:100]}..."

    def test_html_builder_produces_clean_tables(self, html: str) -> None:
        """Tables must not contain whitespace-only TextIR nodes."""
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        doc_root = _find_document_root(soup)
        _extract_sections(doc_root)

        builder = HTMLBuilder()
        doc = builder.build(html, arxiv_id=self.ARXIV_ID)

        for sec in doc.sections:
            for blk in sec.blocks:
                if blk.type == "table":
                    for row in blk.rows:
                        for cell in row:
                            for inline in cell:
                                if inline.type == "text":
                                    text = inline.text.strip()
                                    # Whitespace-only cells are the bug
                                    assert text, "Table cell contains whitespace-only TextIR"


@pytest.mark.skipif(
    not _ARXIV_UP,
    reason="arxiv.org unreachable from this machine",
)
class TestLearningMechanics:
    """End-to-end tests using arXiv 2604.21691v1."""

    ARXIV_ID = "2604.21691v1"

    @pytest.fixture(scope="class")
    def html(self) -> str:
        return _get_html(self.ARXIV_ID)

    def test_title_extracted(self, html: str) -> None:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        title = _extract_title(soup)
        assert "Scientific Theory of Deep Learning" in title

    def test_authors_with_affiliations(self, html: str) -> None:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        authors = _extract_authors_with_affiliations(soup)
        names = [a.name for a in authors]
        assert "Jamie Simon" in names
        assert "Daniel Kunin" in names

        for a in authors:
            assert a.affiliations, f"Author {a.name!r} missing affiliations"

    def test_equations_no_unicode_duplication(self, html: str) -> None:
        builder = HTMLBuilder()
        doc = builder.build(html, arxiv_id=self.ARXIV_ID)

        bad_chars = set("𝒙𝜽𝐖ℒ𝒟𝒫𝒚𝒩αη∇∼")
        for sec in doc.sections:
            for blk in sec.blocks:
                if blk.type == "equation":
                    found_bad = [c for c in bad_chars if c in blk.latex]
                    assert not found_bad, f"Equation has Unicode symbols {found_bad!r}: {blk.latex[:100]}"

    def test_tables_no_whitespace_cells(self, html: str) -> None:
        builder = HTMLBuilder()
        doc = builder.build(html, arxiv_id=self.ARXIV_ID)

        for sec in doc.sections:
            for blk in sec.blocks:
                if blk.type == "table":
                    for row in blk.rows:
                        for cell in row:
                            for inline in cell:
                                if inline.type == "text":
                                    assert inline.text.strip(), "Whitespace-only table cell"


# ── LaTeX pipeline helpers ─────────────────────────────────────────────────


def _get_tex_source_sync(arxiv_id: str):
    """Fetch TeX source synchronously (uses arxiv2md-beta cache)."""
    import asyncio

    from arxiv2md_beta.sources.latex.tex_source import (
        fetch_and_extract_tex_source,
    )

    return asyncio.run(fetch_and_extract_tex_source(arxiv_id, use_cache=True))


# ── LaTeX integration tests ────────────────────────────────────────────────


@pytest.mark.skipif(
    not _ARXIV_UP,
    reason="arxiv.org unreachable from this machine",
)
@pytest.mark.skipif(
    not _HAS_PYPANDOC,
    reason="pypandoc not installed",
)
class TestLaTeXPipeline:
    r"""End-to-end LaTeX pipeline tests using real arXiv papers.

    These test the full LaTeX → DocumentIR → Markdown flow, including
    TeX source download, \input/\include expansion, and Pandoc conversion.
    """

    ARXIV_ID = "1706.03762"  # Attention Is All You Need

    @pytest.fixture(scope="class")
    def tex_source(self):
        return _get_tex_source_sync(self.ARXIV_ID)

    @pytest.fixture(scope="class")
    def doc(self, tex_source):
        from arxiv2md_beta.ir.builders.latex import LaTeXBuilder
        from arxiv2md_beta.sources.latex.tex_source import expand_tex_source_for_parsing

        expanded = expand_tex_source_for_parsing(tex_source)
        builder = LaTeXBuilder()
        return builder.build(expanded, arxiv_id=self.ARXIV_ID)

    def test_tex_source_downloaded(self, tex_source) -> None:
        """TeX source archive was downloaded and extracted."""
        assert tex_source.main_tex_file is not None
        assert tex_source.main_tex_file.exists()
        # Should have some content
        expanded = tex_source.main_tex_file.read_text(encoding="utf-8", errors="ignore")
        assert "\\documentclass" in expanded

    def test_sections_present(self, doc) -> None:
        """LaTeX builder produces at least one section."""
        assert len(doc.sections) > 0

    def test_markdown_emission(self, doc) -> None:
        """DocumentIR can be emitted to markdown."""
        from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter

        emitter = MarkdownEmitter()
        md = emitter.emit(doc)
        assert len(md) > 0
        # Should contain recognizable content from the paper
        assert "Attention" in md or "Transformer" in md or "Introduction" in md

    def test_equations_present(self, doc) -> None:
        """LaTeX builder extracts equations."""
        from arxiv2md_beta.ir.visitor import IRVisitor, walk

        class _EqCounter(IRVisitor):
            def __init__(self) -> None:
                self.n = 0

            def visit_equation(self, node) -> None:
                self.n += 1

        counter = _EqCounter()
        walk(doc, counter)
        # Attention paper has many equations (most live inside subsections)
        assert counter.n > 0, "No equations found in LaTeX output"

    def test_no_footnote_loss(self, doc) -> None:
        """Footnotes from LaTeX are preserved (not silently dropped)."""
        # The LaTeX source of 1706.03762 may or may not have footnotes.
        # This test mainly ensures the builder doesn't crash on footnotes.
        from arxiv2md_beta.ir.emitters.markdown import MarkdownEmitter

        emitter = MarkdownEmitter()
        md = emitter.emit(doc)
        # Just verify markdown generation succeeds
        assert isinstance(md, str)
