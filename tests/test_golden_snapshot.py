"""Golden snapshot of the LaTeX-fixture IR pipeline output.

Safety net for the 2026-07-19 refactor.
Locks the exact markdown (main / refs / appendix) and structured JSON
(meta / document / assets) produced by running
``LaTeXBuilder -> PassPipeline -> MarkdownEmitter / JsonEmitter`` over
``tests/fixtures/sample_paper.tex``.

If the refactor intentionally changes output, regenerate the golden files:

    GOLDEN_REGEN=1 python -m pytest tests/test_golden_snapshot.py

Each regen prints the unified diff (visible with ``-s``) and reports it in
the skip reason (visible via ``-ra``); "content unchanged" skips are called
out so a no-op regen is never mistaken for a real regeneration.

Any *unintended* change fails the test.
"""

from __future__ import annotations

import difflib
import json
import os
import tempfile
from pathlib import Path

import pytest

from arxiv2md_beta.config import get_settings
from arxiv2md_beta.ir import (
    LaTeXBuilder,
)
from arxiv2md_beta.ir.emitters.json_emitter import JsonEmitter
from arxiv2md_beta.ir.resolvers import ImageResolver
from arxiv2md_beta.ir.transforms import build_default_pipeline
from arxiv2md_beta.sources.latex.includes import resolve_latex_includes

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "sample_paper.tex"
GOLDEN_DIR = Path(__file__).resolve().parent / "golden"
_REGEN = os.environ.get("GOLDEN_REGEN") == "1"


def _build_doc():
    tex = resolve_latex_includes(FIXTURE, FIXTURE.parent)
    doc = LaTeXBuilder(image_resolver=ImageResolver()).build(tex, arxiv_id="sample", title="A Sample Paper for Testing")
    # The canonical pass factory — the golden must lock the same sequence the
    # ingestion paths run, not a parallel hand-built pipeline.
    pipeline = build_default_pipeline(
        parser="latex",
        reference_section_titles=get_settings().ingestion.reference_section_titles,
    )
    pipeline.run(doc)
    return doc


def _emit_parts(doc):
    # Lazy import: arxiv2md_beta.ingestion package init pulls in cli, which
    # would cycle if loaded at test-module import time. By runtime the app
    # graph is already loaded.
    from arxiv2md_beta.ingestion.finalize.finalize import emit_split_markdown

    # Use the shared finalization helper so the golden reflects real
    # production output (single format+clean pass, sidecars without abstract).
    main_md, refs_md, appx_md = emit_split_markdown(
        doc,
        reference_section_titles=get_settings().ingestion.reference_section_titles,
    )
    return main_md, refs_md, appx_md


def _emit_json(doc):
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        JsonEmitter(mode="full").write_bundle(doc, tmp_path, images_subdir="images", emit_graph_csv=False)
        meta = json.loads((tmp_path / "paper.meta.json").read_text())
        document = json.loads((tmp_path / "paper.document.json").read_text())
        assets = json.loads((tmp_path / "paper.assets.json").read_text())
    return meta, document, assets


def _check(golden_name: str, actual: str) -> None:
    golden_path = GOLDEN_DIR / golden_name
    if _REGEN:
        # Regen used to silently overwrite and skip: nobody could see WHAT
        # changed, and an unchanged regen looked identical to a real one
        # (audit5 T-4). Show the diff, and distinguish the no-op case.
        old = golden_path.read_text() if golden_path.exists() else None
        if old == actual:
            pytest.skip(f"{golden_name}: regen requested, content unchanged")
            return
        golden_path.parent.mkdir(parents=True, exist_ok=True)
        golden_path.write_text(actual)
        diff = "".join(
            difflib.unified_diff(
                (old or "").splitlines(keepends=True),
                actual.splitlines(keepends=True),
                fromfile=f"golden/{golden_name}" if old else "/dev/null",
                tofile=f"regenerated/{golden_name}",
                n=2,
            )
        )
        print(diff)  # visible with -s
        shown = diff if len(diff) <= 1500 else diff[:1500] + "\n... (truncated)"
        pytest.skip(f"regenerated {golden_name}; diff:\n{shown}")
        return
    assert golden_path.exists(), f"golden file missing: {golden_path}. Run with GOLDEN_REGEN=1 to create."
    expected = golden_path.read_text()
    assert actual == expected, (
        f"{golden_name} drifted. If intended, regenerate with GOLDEN_REGEN=1.\n"
        f"--- expected (first 500 chars) ---\n{expected[:500]}\n"
        f"--- actual (first 500 chars) ---\n{actual[:500]}"
    )


def _check_json(golden_name: str, obj) -> None:
    _check(golden_name, json.dumps(obj, indent=2, sort_keys=True) + "\n")


@pytest.fixture(scope="module")
def doc():
    return _build_doc()


@pytest.fixture(scope="module")
def parts(doc):
    return _emit_parts(doc)


@pytest.fixture(scope="module")
def json_parts(doc):
    return _emit_json(doc)


@pytest.mark.parametrize(
    "idx,name",
    [(0, "sample_paper.main.md"), (1, "sample_paper.refs.md"), (2, "sample_paper.appendix.md")],
)
def test_markdown_golden(parts, idx, name):
    actual = parts[idx]
    if actual is None:
        if name == "sample_paper.refs.md":
            # The fixture ships a .bbl, so references must always split out —
            # None here means a fixture/builder regression, not "no coverage".
            pytest.fail("references split is empty; sample_paper.bbl went missing?")
        pytest.skip(f"{name} is empty (no appendix section in fixture)")
    _check(name, actual)


def test_meta_json_golden(json_parts):
    _check_json("sample_paper.meta.json", json_parts[0])


def test_document_json_golden(json_parts):
    _check_json("sample_paper.document.json", json_parts[1])


def test_assets_json_golden(json_parts):
    _check_json("sample_paper.assets.json", json_parts[2])


def test_regen_reports_diff(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """audit5 T-4: regen must surface WHAT changed, not silently overwrite."""
    import tests.test_golden_snapshot as gs

    monkeypatch.setattr(gs, "GOLDEN_DIR", tmp_path)
    monkeypatch.setattr(gs, "_REGEN", True)
    (tmp_path / "g.txt").write_text("old\ncontent\n", encoding="utf-8")
    with pytest.raises(pytest.skip.Exception) as excinfo:
        gs._check("g.txt", "new\ncontent\n")
    reason = str(excinfo.value)
    assert "-old" in reason and "+new" in reason
    assert (tmp_path / "g.txt").read_text(encoding="utf-8") == "new\ncontent\n"

    # A no-op regen must not masquerade as a real regeneration.
    with pytest.raises(pytest.skip.Exception) as excinfo2:
        gs._check("g.txt", "new\ncontent\n")
    assert "unchanged" in str(excinfo2.value)


# ── HTML (the default parse path) ─────────────────────────────────────
# The LaTeX golden existed from the 2026-07 refactor on, but the default
# HTML path had none: the "figure without img dropped" class of bug could
# ship because nothing locked the HTML output byte-for-byte.

HTML_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "sample_arxiv.html"


def _build_html_doc():
    from arxiv2md_beta.ir import HTMLBuilder

    html = HTML_FIXTURE.read_text(encoding="utf-8")
    doc = HTMLBuilder(image_resolver=ImageResolver()).build(html, arxiv_id="sample")
    pipeline = build_default_pipeline(
        parser="html",
        reference_section_titles=get_settings().ingestion.reference_section_titles,
    )
    pipeline.run(doc)
    return doc


@pytest.fixture(scope="module")
def html_parts():
    return _emit_parts(_build_html_doc())


@pytest.mark.parametrize(
    "idx,name",
    [(0, "sample_arxiv.main.md"), (1, "sample_arxiv.refs.md"), (2, "sample_arxiv.appendix.md")],
)
def test_html_markdown_golden(html_parts, idx, name):
    actual = html_parts[idx]
    if actual is None:
        pytest.skip(f"{name} is empty (no such section in the HTML fixture)")
    _check(name, actual)
