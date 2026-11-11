"""Query model for arXiv ingestion."""

from __future__ import annotations

from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ArxivQuery(BaseModel):
    """Parsed arXiv query details."""

    input_text: str
    arxiv_id: str
    version: str | None = None
    html_url: str
    ar5iv_url: str


class LocalQueryBase(BaseModel):
    """Fields shared by every local-file query (archive or HTML)."""

    input_text: str
    id: UUID
    cache_dir: Path
    # Optional metadata override
    title: str | None = None
    authors: list[str] = Field(default_factory=list)
    submission_date: str | None = None


class LocalArchiveQuery(LocalQueryBase):
    """Parsed local archive (tar.gz/zip) query details."""

    archive_path: Path
    archive_type: Literal["tar.gz", "tgz", "zip"]


class LocalHtmlQuery(LocalQueryBase):
    """Parsed local HTML file query details."""

    html_path: Path
    source: str = "Local"  # Source identifier (e.g., "ScienceRobotics", "Local")
