"""arxiv2md-beta: Convert arXiv papers to Markdown with image support."""

from importlib import metadata

try:
    __version__: str = metadata.version("arxiv2md-beta")
except metadata.PackageNotFoundError:  # pragma: no cover - non-installed checkout
    __version__ = "unknown"
