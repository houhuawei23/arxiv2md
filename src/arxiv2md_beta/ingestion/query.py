"""Input semantics: typed query models, user-input parsing, section-filter collection.

Everything between the CLI string and the ingestion entry points lives here:
``parse_arxiv_input`` / ``parse_local_archive`` / ``parse_local_html`` turn raw
input into the typed queries consumed by the unified ingestion signature
``(params, query, sections, dir)``; :func:`collect_sections` normalizes the
``--sections`` filter values.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final, Literal
from urllib.parse import urlparse
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import BaseModel, Field

from arxiv2md_beta.config import get_settings
from arxiv2md_beta.exceptions import UserInputError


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


_ARXIV_PATH_KINDS: Final = {"abs", "pdf", "html"}
# Old-style ids also come classified ("math.GT/0309136") — the subject class
# may carry a dot-suffix before the slash.
_ARXIV_ID_RE: Final = re.compile(
    r"^(?P<base>(\d{4}\.\d{4,5}|[a-zA-Z-]+(?:\.[a-zA-Z]{2})?/\d{7}))(v(?P<version>\d+))?$",
)


def parse_arxiv_input(input_text: str) -> ArxivQuery:
    """Parse a raw arXiv ID or URL into a normalized query object."""
    raw = input_text.strip()
    if not raw:
        raise UserInputError("input_text cannot be empty")

    normalized_id, version = _extract_arxiv_id(raw)
    s = get_settings()
    host = s.urls.arxiv_host
    html_url = f"https://{host}/html/{normalized_id}"
    ar5iv_url = f"{s.urls.ar5iv_html_base.rstrip('/')}/{normalized_id}"

    return ArxivQuery(
        input_text=raw,
        arxiv_id=normalized_id,
        version=version,
        html_url=html_url,
        ar5iv_url=ar5iv_url,
    )


def _stable_local_cache_id(path: Path) -> UUID:
    """Deterministic cache id for a local input file.

    Keyed on the resolved path plus mtime/size, so converting the same file
    twice reuses its extraction cache. The old per-invocation ``uuid4`` made
    the cache directory unreachable forever and grew it without bound.
    """
    try:
        st = path.stat()
        fingerprint = f"file://{path}?mtime_ns={st.st_mtime_ns}&size={st.st_size}"
    except OSError:
        fingerprint = f"file://{path}"
    return uuid5(NAMESPACE_URL, fingerprint)


def parse_local_archive(input_text: str) -> LocalArchiveQuery:
    """Parse a local archive path (tar.gz, tgz, or zip) into a query object.

    Parameters
    ----------
    input_text : str
        Path to local archive file (e.g., /path/to/paper.tar.gz or /path/to/paper.zip)

    Returns:
    -------
    LocalArchiveQuery
        Parsed query object

    Raises:
    ------
    UserInputError
        If the path does not exist or is not a valid archive file
    """
    raw = input_text.strip()
    if not raw:
        raise UserInputError("input_text cannot be empty")

    archive_path = Path(raw).expanduser().resolve()

    if not archive_path.exists():
        raise UserInputError(f"Archive file not found: {archive_path}")

    if not archive_path.is_file():
        raise UserInputError(f"Path is not a file: {archive_path}")

    # Determine archive type from extension
    archive_type = _get_archive_type(archive_path)
    if not archive_type:
        raise UserInputError(
            f"Unsupported archive format: {archive_path.suffix}. Supported formats: .tar.gz, .tgz, .zip"
        )

    query_id = _stable_local_cache_id(archive_path)

    return LocalArchiveQuery(
        input_text=raw,
        archive_path=archive_path,
        archive_type=archive_type,  # type: ignore[arg-type]
        id=query_id,
        cache_dir=get_settings().resolved_cache_path() / str(query_id),
    )


def is_local_html_path(input_text: str) -> bool:
    """Check if input looks like a local HTML file path.

    Parameters
    ----------
    input_text : str
        Input string to check

    Returns:
    -------
    bool
        True if input appears to be a local HTML file path
    """
    raw = input_text.strip()
    if not raw:
        return False

    # Check if it looks like a path and ends with .html or .htm
    if "/" in raw or raw.startswith((".", "~", "/")):
        lower = raw.lower()
        if lower.endswith((".html", ".htm")):
            return True

    # Also check if it's an existing HTML file
    try:
        path = Path(raw).expanduser()
        if path.exists() and path.is_file():
            return path.suffix.lower() in (".html", ".htm")
    except (OSError, ValueError):
        pass

    return False


def parse_local_html(input_text: str) -> LocalHtmlQuery:
    """Parse a local HTML file path into a query object.

    Parameters
    ----------
    input_text : str
        Path to local HTML file (e.g., /path/to/paper.html)

    Returns:
    -------
    LocalHtmlQuery
        Parsed query object

    Raises:
    ------
    UserInputError
        If the path does not exist or is not a valid HTML file
    """
    raw = input_text.strip()
    if not raw:
        raise UserInputError("input_text cannot be empty")

    html_path = Path(raw).expanduser().resolve()

    if not html_path.exists():
        raise UserInputError(f"HTML file not found: {html_path}")

    if not html_path.is_file():
        raise UserInputError(f"Path is not a file: {html_path}")

    # Validate it's an HTML file
    if html_path.suffix.lower() not in (".html", ".htm"):
        raise UserInputError(f"Unsupported file format: {html_path.suffix}. Supported formats: .html, .htm")

    query_id = _stable_local_cache_id(html_path)

    return LocalHtmlQuery(
        input_text=raw,
        html_path=html_path,
        id=query_id,
        cache_dir=get_settings().resolved_cache_path() / str(query_id),
    )


def is_local_archive_path(input_text: str) -> bool:
    """Check if input looks like a local archive path.

    Parameters
    ----------
    input_text : str
        Input string to check

    Returns:
    -------
    bool
        True if input appears to be a local archive path
    """
    raw = input_text.strip()
    if not raw:
        return False

    # Check if it looks like a path (contains / or starts with . or ~)
    # and ends with supported archive extension
    if "/" in raw or raw.startswith((".", "~", "/")):
        lower = raw.lower()
        if lower.endswith((".tar.gz", ".tgz", ".zip")):
            return True

    # Also check if it's an existing file
    try:
        path = Path(raw).expanduser()
        if path.exists() and path.is_file():
            return _get_archive_type(path) is not None
    except (OSError, ValueError):
        pass

    return False


def collect_sections(sections_csv: str | None, section_list: list[str] | None) -> list[str]:
    """Collect section filters from comma-separated string and repeated --section values."""
    values: list[str] = []
    if sections_csv:
        values.extend(sections_csv.split(","))
    if section_list:
        values.extend(section_list)
    return [value.strip() for value in values if value and value.strip()]


def _get_archive_type(path: Path) -> str | None:
    """Determine archive type from file path.

    Parameters
    ----------
    path : Path
        File path to check

    Returns:
    -------
    str | None
        Archive type ("tar.gz", "tgz", "zip") or None if not recognized
    """
    name_lower = path.name.lower()

    if name_lower.endswith(".tar.gz"):
        return "tar.gz"
    elif name_lower.endswith(".tgz"):
        return "tgz"
    elif name_lower.endswith(".zip"):
        return "zip"

    return None


def _extract_arxiv_id(raw: str) -> tuple[str, str | None]:
    """Extract and normalize an arXiv identifier from raw input."""
    cleaned = _strip_arxiv_prefix(raw)
    if _looks_like_url(cleaned):
        return _extract_from_url(cleaned)
    return _normalize_id(cleaned)


def _strip_arxiv_prefix(value: str) -> str:
    if value.lower().startswith("arxiv:"):
        return value.split(":", 1)[1].strip()
    return value


def _looks_like_url(value: str) -> bool:
    # Check for full URLs
    if value.startswith(("http://", "https://", "arxiv.org/")):
        return True
    # Check for path-style inputs like "html/2501.11120v1" or "abs/2501.11120v1"
    if "/" in value:
        first_part = value.split("/")[0]
        if first_part in _ARXIV_PATH_KINDS:
            return True
    return False


def _extract_from_url(url: str) -> tuple[str, str | None]:
    # Handle path-style inputs like "html/2501.11120v1" or "abs/2501.11120v1".
    # Normalize onto the CONFIGURED host: hardcoding arxiv.org here while the
    # strict check below compares against urls.arxiv_host (mirror setups)
    # rejected valid path-style input with "Unsupported host".
    if not url.startswith(("http://", "https://", "arxiv.org/")):
        first_part = url.split("/")[0]
        if first_part in _ARXIV_PATH_KINDS:
            url = f"https://{get_settings().urls.arxiv_host}/{url}"

    if url.startswith("arxiv.org/"):
        url = f"https://{url}"

    parsed = urlparse(url)
    host = get_settings().urls.arxiv_host
    # Exact hostname compare: the old substring test admitted hosts like
    # "evil-arxiv.org" and "arxiv.org.evil.com" (audit4 P3; mirror.py already
    # compared exactly).
    hostname = parsed.hostname or ""
    if parsed.netloc and hostname != host:
        raise UserInputError(f"Unsupported host: {parsed.netloc}")

    path_parts = [part for part in parsed.path.split("/") if part]
    if not path_parts:
        raise UserInputError("Invalid arXiv URL: missing path")

    if path_parts[0] in _ARXIV_PATH_KINDS and len(path_parts) >= 2:
        kind = path_parts[0]
        arxiv_part = path_parts[1]
        if kind == "pdf" and arxiv_part.endswith(".pdf"):
            arxiv_part = arxiv_part[: -len(".pdf")]
        return _normalize_id(arxiv_part)

    # Accept direct paths like /<id> or /<id>vN
    return _normalize_id(path_parts[0])


def _normalize_id(value: str) -> tuple[str, str | None]:
    match = _ARXIV_ID_RE.match(value)
    if not match:
        raise UserInputError(f"Unrecognized arXiv identifier: {value}")

    base = match.group("base")
    version_digits = match.group("version")
    version = f"v{version_digits}" if version_digits else None
    normalized = f"{base}{version}" if version else base
    return normalized, version
