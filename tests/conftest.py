"""Pytest configuration and fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest

from arxiv2md_beta.config import load_settings, reset_settings_cache
from tests.fixtures import FIXTURES_DIR


@pytest.fixture(autouse=True)
def _test_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Use bundled environments/test.yml and a clean settings cache per test.

    The cache root is redirected into the test's tmp dir (audit5 T-3): the
    bundle default is the user's real ``~/.cache/arxiv2md-beta``, which
    real-paper tests and any cache-exercising unit test must not touch.
    """
    reset_settings_cache()
    monkeypatch.setenv("ARXIV2MD_BETA_CACHE__DIR", str(tmp_path / "cache"))
    load_settings(environment="test", force_reload=True)
    yield
    reset_settings_cache()


@pytest.fixture
def sample_html() -> str:
    """Load sample arXiv HTML content."""
    return (FIXTURES_DIR / "sample_arxiv.html").read_text(encoding="utf-8")
