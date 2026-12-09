"""Structural guards that CLI options actually reach the consuming layer.

A recurring bug class in this repo: a flag is parsed and stored on
``ConvertParams`` but some (or every) real call site never forwards it, so the
option silently does nothing. These tests fail when a forwarding site is
added without the parameter.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "arxiv2md_beta"


def _calls(func_name: str):
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
                if called == func_name:
                    yield path, node


def test_every_create_paper_output_dir_call_threads_naming_scheme() -> None:
    """--naming-scheme used to reach only the filename, never the directory."""
    missing = [
        f"{path.relative_to(SRC)}:{node.lineno}"
        for path, node in _calls("create_paper_output_dir")
        if "naming_scheme" not in {kw.arg for kw in node.keywords}
    ]
    assert not missing, (
        "create_paper_output_dir called without naming_scheme= (the flag would be "
        f"silently ignored for the directory name): {missing}"
    )


def test_main_markdown_filename_uses_the_same_scheme() -> None:
    from arxiv2md_beta.ingestion.finalize.persist import _resolve_output_filename

    common = {
        "submission_date": "20250110",
        "title": "Some Title",
        "fallback_md_stem": "2501.12345",
        "source": "Arxiv",
        "short": None,
    }
    classic = _resolve_output_filename(naming_scheme="classic", **common)
    arxiv_ym = _resolve_output_filename(naming_scheme="arxiv-ym", **common)
    assert classic.startswith("20250110-")
    # arxiv-ym is an internal fixed scheme: the main file is always paper.md.
    assert arxiv_ym == "paper.md"
