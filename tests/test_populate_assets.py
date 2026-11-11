"""audit6 B4: raster assets must reach ``doc.assets`` on every input path.

``paper.assets.json`` is built from ``doc.assets``, but ``_populate_assets``
used to run only on the remote-HTML path — the local-archive, local-HTML and
LaTeX paths listed only inline SVGs while every raster image went missing.
"""

from __future__ import annotations

from pathlib import Path


def test_populate_assets_records_stem_and_index(tmp_path: Path) -> None:
    from arxiv2md_beta.ingestion.build.builders import populate_assets
    from arxiv2md_beta.ir.document import DocumentIR, PaperMetadata
    from arxiv2md_beta.ir.resolvers import ImageResolver

    images_dir = tmp_path / "images"
    images_dir.mkdir()
    fig1 = images_dir / "fig1.png"
    fig1.write_bytes(b"\x89PNG fake")
    fig2 = images_dir / "x2.png"
    fig2.write_bytes(b"\x89PNG fake")

    resolver = ImageResolver(stem_map={"fig1": fig1}, index_map={1: fig2})
    doc = DocumentIR(metadata=PaperMetadata(arxiv_id="t"))
    populate_assets(doc, resolver, tmp_path)

    paths = {a.path for a in doc.assets}
    assert "images/fig1.png" in paths
    assert "images/x2.png" in paths
    by_path = {a.path: a for a in doc.assets}
    assert getattr(by_path["images/fig1.png"], "tex_stem", None) == "fig1"
    assert getattr(by_path["images/x2.png"], "figure_index", None) == 1


def test_build_latex_document_populates_assets(tmp_path: Path) -> None:
    """LaTeX path: ``paper.assets.json`` must see the raster figure too."""
    from arxiv2md_beta.ingestion.build.builders import build_latex_document

    images_dir = tmp_path / "images"
    images_dir.mkdir()
    img = images_dir / "fig1.png"
    img.write_bytes(b"\x89PNG fake")

    tex = (
        r"\documentclass{article}" + "\n"
        r"\begin{document}" + "\n"
        r"\section{Intro}" + "\n"
        r"\includegraphics{fig1.png}" + "\n"
        r"\end{document}"
    )
    doc = build_latex_document(
        tex,
        arxiv_id="t",
        image_path_map={"fig1.png": img, "fig1": img},
        base_dir=tmp_path,
        title="T",
        authors=None,
        abstract=None,
        images_subdir="images",
        section_filter_mode="exclude",
        sections=None,
        remove_refs=False,
        paper_output_dir=tmp_path,
    )
    assert any(getattr(a, "path", "") == "images/fig1.png" for a in doc.assets), (
        "LaTeX path must record raster assets on doc.assets"
    )
