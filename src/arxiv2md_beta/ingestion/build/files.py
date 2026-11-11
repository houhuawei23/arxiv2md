"""Image-copy helpers shared by the local-archive and local-HTML paths."""

from __future__ import annotations

from pathlib import Path

from arxiv2md_beta.utils.file_copy import copy_images_flat

# Union of the extension sets the two local paths used to carry separately:
# the local-archive copy list had ``.pdf`` but no ``.bmp``/``.ico``, the
# local-HTML list had ``.bmp``/``.ico`` but no ``.pdf`` — audit-identified
# drift. Using the union for both paths strictly widens what gets copied
# (a paper's raster/diagram assets are never dropped); it never removes a
# file either path previously copied.
IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".bmp", ".ico", ".pdf"})


def collect_image_sources(root: Path) -> list[Path]:
    """Every file under *root* whose extension is in :data:`IMAGE_EXTENSIONS`."""
    return [img for ext in sorted(IMAGE_EXTENSIONS) for img in root.rglob(f"*{ext}")]


def copy_images_into(sources: list[Path], images_dir: Path) -> int:
    """Copy *sources* flat into *images_dir* (same-name collisions get ``_1``/``_2``)."""
    return copy_images_flat(sources, images_dir)
