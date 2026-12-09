"""Concurrent-swap safety of the TeX extract cache (Phase 0.2 regression).

The extract dir is shared between concurrent conversions of the same paper.
Info extraction must happen on the task-private staging tree (a concurrent
task's rmtree+rename of the shared path must not be able to pull the tree out
from under our reads), and the returned TexSourceInfo must point at the
canonical cache path, not the since-renamed staging dir.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import arxiv2md_beta.sources.latex.tex_source as tex_source
from arxiv2md_beta.sources.latex.tex_source import extract_local_archive


def _make_zip(archive: Path) -> None:
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("main.tex", "\\documentclass{article}\\begin{document}hi\\end{document}")
        handle.writestr("fig.png", b"\x89PNG fake")


def test_local_extract_reads_staging_and_rebases_info(tmp_path: Path, monkeypatch) -> None:
    archive = tmp_path / "paper.zip"
    _make_zip(archive)
    # output_dir IS the extraction target when passed explicitly (this is how
    # ingestion/local.py calls it: query.cache_dir / "extracted").
    extracted_dir = tmp_path / "out"

    seen_dirs: list[Path] = []
    real_info = tex_source._extract_info_from_dir

    def spy_info(directory: Path) -> tex_source.TexSourceInfo:
        seen_dirs.append(directory)
        return real_info(directory)

    monkeypatch.setattr(tex_source, "_extract_info_from_dir", spy_info)
    info = extract_local_archive(archive, output_dir=extracted_dir)

    # Info was read from the private staging dir, not the shared cache path.
    assert len(seen_dirs) == 1
    assert seen_dirs[0] != extracted_dir
    assert ".tmp-" in seen_dirs[0].name

    # The returned info is re-rooted onto the canonical cache path.
    assert info.extracted_dir == extracted_dir
    assert extracted_dir.is_dir()
    for path in [*info.all_images, *info.image_files.values()]:
        assert extracted_dir in path.parents or path.parent == extracted_dir
        assert path.exists()
        assert seen_dirs[0] not in path.parents
    if info.main_tex_file is not None:
        assert info.main_tex_file.exists()


def test_local_extract_failure_cleans_only_staging(tmp_path: Path, monkeypatch) -> None:
    """A failed extraction must not rmtree the shared dir another task may use."""
    archive = tmp_path / "paper.zip"
    _make_zip(archive)
    extracted_dir = tmp_path / "out" / "extracted"
    extracted_dir.mkdir(parents=True)
    sentinel = extracted_dir / "previous.tex"
    sentinel.write_text("\\documentclass{article}", encoding="utf-8")

    def boom(archive_path: Path, output_dir: Path) -> None:
        raise tex_source.ArchiveExtractionError("simulated corruption")

    monkeypatch.setattr(tex_source, "_extract_zip_archive", boom)
    try:
        extract_local_archive(archive, output_dir=extracted_dir, use_cache=False)
    except tex_source.ArchiveExtractionError:
        pass
    else:  # pragma: no cover
        raise AssertionError("expected ArchiveExtractionError")

    # The pre-existing shared extract survives; only staging debris is gone.
    assert sentinel.exists()
    assert not any(".tmp-" in p.name for p in extracted_dir.parent.iterdir())


async def test_fresh_extract_reverifies_after_swap(tmp_path, monkeypatch) -> None:
    """audit6 B10 regression: the fresh path re-verifies info paths after the swap.

    Mirrors the cache-hit path's ``_info_paths_intact`` guard. A concurrent conversion can rmtree the
    shared extract dir in the window between our rename and the caller's first read; without the
    re-check the
    caller keeps dangling paths that fail with ENOENT. The fix re-extracts
    once when the rebase lands on a vanished tree.
    """
    import io
    import shutil
    import tarfile

    cache_dir = tmp_path / "cache"
    monkeypatch.setattr(tex_source, "cache_dir_for", lambda arxiv_id, version: cache_dir)
    tex_source_path = cache_dir / "tex_source.tar.gz"

    def make_tarball() -> None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        data = b"\\documentclass{article}\\begin{document}hi\\end{document}"
        with tarfile.open(tex_source_path, "w:gz") as tf:
            ti = tarfile.TarInfo("main.tex")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))

    async def fake_mirror_fallback(url, **kwargs) -> None:
        make_tarball()

    monkeypatch.setattr(tex_source, "with_mirror_fallback", fake_mirror_fallback)

    rebase_calls = {"n": 0}
    real_rebase = tex_source._rebase_tex_info

    def flaky_rebase(info, old_root, new_root):
        rebased = real_rebase(info, old_root, new_root)
        rebase_calls["n"] += 1
        if rebase_calls["n"] == 1:
            # Simulate the concurrent rmtree landing just after our swap.
            shutil.rmtree(new_root)
        return rebased

    monkeypatch.setattr(tex_source, "_rebase_tex_info", flaky_rebase)

    info = await tex_source.fetch_and_extract_tex_source("2311.15127", use_cache=False)
    assert rebase_calls["n"] == 2, "first swap raced a concurrent rmtree; must re-extract once"
    assert info.main_tex_file is not None and info.main_tex_file.exists()
    assert info.extracted_dir == cache_dir / "tex_extracted"


async def test_refreshed_tarball_invalidates_old_extract(tmp_path: Path, monkeypatch) -> None:
    """A fresh tarball whose extraction failed must not serve the previous extract.

    The extract is tagged with the tarball's size+mtime; a mismatch forces a
    local re-extract (no re-download, no stale v1 images/affiliations).
    """
    import io
    import tarfile

    import respx

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    monkeypatch.setattr(tex_source, "cache_dir_for", lambda arxiv_id, version: cache_dir)

    tarball = cache_dir / "tex_source.tar.gz"
    extracted = cache_dir / "tex_extracted"
    extracted.mkdir()
    (extracted / "main.tex").write_text("OLD VERSION", encoding="utf-8")
    tarball.write_bytes(b"old tarball")
    tex_source._write_extract_stamp(tarball, extracted)
    assert tex_source._extract_matches_tarball(tarball, extracted)

    def _write_tar(content: str) -> None:
        with tarfile.open(tarball, "w:gz") as tar:
            data = content.encode()
            member = tarfile.TarInfo("main.tex")
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))

    # v2 lands, its extraction "fails": the old extract is still on disk.
    _write_tar("NEW VERSION")
    assert not tex_source._extract_matches_tarball(tarball, extracted)

    with respx.mock:  # no routes: any network attempt fails the test
        info = await tex_source.fetch_and_extract_tex_source("2501.12345", use_cache=True)

    assert info.main_tex_file is not None
    assert info.main_tex_file.read_text(encoding="utf-8") == "NEW VERSION"
