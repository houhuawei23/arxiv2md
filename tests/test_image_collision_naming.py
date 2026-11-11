"""audit5 G3-1: same-stem images must not race to write one output file.

TeX trees commonly ship figures with identical basenames in different
subdirectories. Per-worker stem-derived names made them overwrite each
other (torn PNG under concurrency) and the last writer silently won the
stem→image mapping.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from arxiv2md_beta.images.processor import (
    _atomic_write,
    _process_single_image,
    _unique_output_names,
)


class TestUniqueOutputNames:
    def test_same_stem_different_dirs_get_suffixes(self):
        a = Path("figures/fig.png")
        b = Path(" appendix/fig.png")
        names = _unique_output_names([a, b])
        assert names[a] == "fig.png"
        assert names[b] == "fig_1.png"

    def test_pdf_and_raster_collide_on_png(self):
        pdf = Path("f/fig.pdf")
        raster = Path("g/fig.png")
        names = _unique_output_names([pdf, raster])
        assert names[pdf] == "fig.png"
        assert names[raster] == "fig_1.png"

    def test_unique_names_stay_untouched(self):
        a = Path("f/a.png")
        b = Path("g/b.png")
        names = _unique_output_names([a, b])
        assert names == {a: "a.png", b: "b.png"}

    def test_three_way_collision_counts_up(self):
        paths = [Path(f"d{i}/fig.png") for i in range(3)]
        names = _unique_output_names(paths)
        assert [names[p] for p in paths] == ["fig.png", "fig_1.png", "fig_2.png"]


class TestAtomicWrite:
    def test_writes_content_and_leaves_no_tmp(self, tmp_path: Path):
        dest = tmp_path / "out.png"

        def write(p: Path) -> None:
            p.write_bytes(b"PNGDATA")

        _atomic_write(write, dest)
        assert dest.read_bytes() == b"PNGDATA"
        assert [f.name for f in tmp_path.iterdir()] == ["out.png"]

    def test_failure_cleans_temp_and_propagates(self, tmp_path: Path):
        dest = tmp_path / "out.png"

        def bad(_p: Path) -> None:
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError, match="boom"):
            _atomic_write(bad, dest)
        assert not dest.exists()
        assert list(tmp_path.iterdir()) == []


class TestAssignedNameProcessing:
    def test_raster_copied_under_assigned_name(self, tmp_path: Path):
        src_dir = tmp_path / "sub"
        src_dir.mkdir()
        src = src_dir / "fig.png"
        src.write_bytes(b"\x89PNG\r\n\x1a\nfake")

        out_dir = tmp_path / "images"
        out_dir.mkdir()

        rel, stem = _process_single_image(
            src, out_dir, assigned_name="fig_1.png", dpi=150, trim_whitespace=False, trim_tolerance=10
        )
        assert (out_dir / "fig_1.png").read_bytes() == src.read_bytes()
        assert rel == Path("images/fig_1.png")
        assert stem == "fig"


class TestEpsAtomicWrite:
    """audit6 B16: EPS→PNG must go through the same atomic write as siblings."""

    def test_eps_png_written_atomically(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        from io import BytesIO

        from PIL import Image

        # A real PNG payload with an .eps name: PIL sniffs content, not the
        # extension, so the EPS branch runs without ghostscript.
        buf = BytesIO()
        Image.new("RGB", (4, 4), (10, 200, 30)).save(buf, "PNG")
        src = tmp_path / "fig.eps"
        src.write_bytes(buf.getvalue())

        out_dir = tmp_path / "images"
        out_dir.mkdir()
        rel, name = _process_single_image(src, out_dir, dpi=150, trim_whitespace=False, trim_tolerance=100)
        out = out_dir / "fig.png"
        assert rel == Path("images") / "fig.png"
        assert name == "fig"
        assert out.is_file()
        assert Image.open(out).size == (4, 4)
        # No .tmp residue from a torn write.
        assert not [f for f in out_dir.iterdir() if ".tmp" in f.name]


class TestTikzSnippetCap:
    """audit6 B14: TikZ snippet compilation must honor images.tikz_snippet_cap.

    Serial pdflatex costs up to ~75s per snippet; an unbounded rglob over a
    TeX-heavy archive could stall one conversion for hours.
    """

    def _make_tex_source(self, tmp_path: Path, snippet_count: int):
        from arxiv2md_beta.contracts import TexSourceInfo

        extracted = tmp_path / "extracted"
        extracted.mkdir()
        main = extracted / "main.tex"
        main.write_text("\\documentclass{article}\\begin{document}hi\\end{document}", encoding="utf-8")
        for i in range(snippet_count):
            (extracted / f"fig{i}.tex").write_text(
                f"\\begin{{tikzpicture}}\\draw (0,0) -- ({i},1);\\end{{tikzpicture}}", encoding="utf-8"
            )
        return TexSourceInfo(
            extracted_dir=extracted,
            main_tex_file=main,
            image_files={},
            all_images=[],
            figure_image_files=[],
        )

    def test_cap_limits_compilation(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        from unittest.mock import MagicMock

        from arxiv2md_beta.images.processor import _compile_tex_figures
        from arxiv2md_beta.settings import get_settings

        monkeypatch.setattr(get_settings().images, "tikz_snippet_cap", 2)
        images_dir = tmp_path / "images"
        images_dir.mkdir()
        info = self._make_tex_source(tmp_path, snippet_count=5)

        def fake_run(cmd, check=False, **kwargs):
            if cmd[0] == "pdflatex":
                outdir = Path(cmd[cmd.index("-output-directory") + 1])
                (outdir / "figure.pdf").write_bytes(b"%PDF-1.4 fake")
                return MagicMock()
            if cmd[0] == "pdftocairo":
                Path(cmd[-1] + ".png").write_bytes(b"\x89PNG fake")
                return MagicMock()
            raise AssertionError(f"unexpected command: {cmd}")

        monkeypatch.setattr("arxiv2md_beta.images.processor.subprocess.run", fake_run)
        results = _compile_tex_figures(info, images_dir)
        assert len(results) == 2, f"cap=2 must limit compilation, got {len(results)}"
        assert {p.name for p in results} == {"figure-1.png", "figure-2.png"}

    def test_cap_zero_is_unlimited(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        from unittest.mock import MagicMock

        from arxiv2md_beta.images.processor import _compile_tex_figures
        from arxiv2md_beta.settings import get_settings

        monkeypatch.setattr(get_settings().images, "tikz_snippet_cap", 0)
        images_dir = tmp_path / "images"
        images_dir.mkdir()
        info = self._make_tex_source(tmp_path, snippet_count=3)

        def fake_run(cmd, check=False, **kwargs):
            if cmd[0] == "pdflatex":
                outdir = Path(cmd[cmd.index("-output-directory") + 1])
                (outdir / "figure.pdf").write_bytes(b"%PDF-1.4 fake")
                return MagicMock()
            if cmd[0] == "pdftocairo":
                Path(cmd[-1] + ".png").write_bytes(b"\x89PNG fake")
                return MagicMock()
            raise AssertionError(f"unexpected command: {cmd}")

        monkeypatch.setattr("arxiv2md_beta.images.processor.subprocess.run", fake_run)
        results = _compile_tex_figures(info, images_dir)
        assert len(results) == 3
