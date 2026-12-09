from __future__ import annotations

import io
import tarfile
import zipfile
from pathlib import Path

import pytest

from arxiv2md_beta.sources.latex.tex_source import ArchiveExtractionError, _extract_tar_archive, _extract_zip_archive


def test_zip_rejects_parent_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("../escaped.txt", "bad")

    with pytest.raises(ArchiveExtractionError, match="suspicious path"):
        _extract_zip_archive(archive, tmp_path / "out")

    assert not (tmp_path / "escaped.txt").exists()


def test_tar_rejects_parent_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "bad.tar.gz"
    payload = b"bad"
    with tarfile.open(archive, "w:gz") as handle:
        member = tarfile.TarInfo("../escaped.txt")
        member.size = len(payload)
        handle.addfile(member, io.BytesIO(payload))

    with pytest.raises(ArchiveExtractionError, match="suspicious path"):
        _extract_tar_archive(archive, tmp_path / "out")

    assert not (tmp_path / "escaped.txt").exists()


def test_tar_rejects_symbolic_links(tmp_path: Path) -> None:
    archive = tmp_path / "link.tar.gz"
    with tarfile.open(archive, "w:gz") as handle:
        member = tarfile.TarInfo("link")
        member.type = tarfile.SYMTYPE
        member.linkname = "outside"
        handle.addfile(member)

    with pytest.raises(ArchiveExtractionError, match="contains link"):
        _extract_tar_archive(archive, tmp_path / "out")


def test_zip_declared_size_bomb_is_rejected(tmp_path: Path, monkeypatch) -> None:
    from arxiv2md_beta.sources.latex import tex_source

    monkeypatch.setattr(tex_source, "_MAX_EXTRACTED_BYTES", 1024)
    archive = tmp_path / "bomb.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
        handle.writestr("big.bin", b"\0" * 10_000)

    with pytest.raises(ArchiveExtractionError, match="decompression bomb"):
        _extract_zip_archive(archive, tmp_path / "out")
    assert not (tmp_path / "out" / "big.bin").exists()


def test_tar_declared_size_bomb_is_rejected(tmp_path: Path, monkeypatch) -> None:
    from arxiv2md_beta.sources.latex import tex_source

    monkeypatch.setattr(tex_source, "_MAX_EXTRACTED_BYTES", 1024)
    archive = tmp_path / "bomb.tar.gz"
    payload = b"\0" * 10_000
    with tarfile.open(archive, "w:gz") as handle:
        member = tarfile.TarInfo("big.bin")
        member.size = len(payload)
        handle.addfile(member, io.BytesIO(payload))

    with pytest.raises(ArchiveExtractionError, match="decompression bomb"):
        _extract_tar_archive(archive, tmp_path / "out")
    assert not (tmp_path / "out" / "big.bin").exists()


def test_single_gz_bomb_is_rejected(tmp_path: Path, monkeypatch) -> None:
    import gzip

    from arxiv2md_beta.sources.latex import tex_source

    monkeypatch.setattr(tex_source, "_MAX_EXTRACTED_BYTES", 1024)
    archive = tmp_path / "big.gz"
    with gzip.open(archive, "wb") as handle:
        handle.write(b"\0" * 10_000)
    (tmp_path / "out").mkdir()

    with pytest.raises(ArchiveExtractionError, match="decompression bomb"):
        _extract_tar_archive(archive, tmp_path / "out")


def test_zip_member_count_cap(tmp_path: Path, monkeypatch) -> None:
    from arxiv2md_beta.sources.latex import tex_source

    monkeypatch.setattr(tex_source, "_MAX_ARCHIVE_MEMBERS", 2)
    archive = tmp_path / "many.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        for i in range(3):
            handle.writestr(f"f{i}.tex", "x")

    with pytest.raises(ArchiveExtractionError, match="too many members"):
        _extract_zip_archive(archive, tmp_path / "out")
