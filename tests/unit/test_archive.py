"""Safe tar extraction and directory replacement tests."""

from __future__ import annotations

import io
import shutil
import tarfile
from pathlib import Path

import pytest

from xarm_upgrader.domain.exceptions import ResourceValidationError
from xarm_upgrader.infrastructure.filesystem.archive import (
    extract_tar_to_temp,
    replace_directory,
)


def _add_file(tar: tarfile.TarFile, name: str, data: bytes = b"x") -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))


def _write_tar(path: Path, members: list[tuple[str, bytes]]) -> Path:
    with tarfile.open(path, "w:gz") as tar:
        for name, data in members:
            if name.endswith("/"):
                info = tarfile.TarInfo(name)
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tar.addfile(info)
            else:
                _add_file(tar, name, data)
    return path


def test_extract_valid_archive_into_temp(tmp_path: Path) -> None:
    archive = _write_tar(
        tmp_path / "pkg.tar.gz",
        [("root/", b""), ("root/file.txt", b"hello")],
    )
    extracted = extract_tar_to_temp(archive, tmp_path)
    try:
        assert (extracted / "root" / "file.txt").read_bytes() == b"hello"
        assert extracted.parent == tmp_path
    finally:
        shutil.rmtree(extracted)


@pytest.mark.parametrize(
    "name",
    [
        "../evil.txt",
        "root/../../evil.txt",
        "/etc/passwd",
        "C:/Windows/evil.txt",
        "root\\..\\evil.txt",
    ],
)
def test_rejects_unsafe_member_names(tmp_path: Path, name: str) -> None:
    archive = _write_tar(tmp_path / "bad.tar.gz", [(name, b"evil")])
    with pytest.raises(ResourceValidationError):
        extract_tar_to_temp(archive, tmp_path)
    assert not list(tmp_path.glob(".xarm-extract-*"))


def test_rejects_symlink_and_hardlink(tmp_path: Path) -> None:
    for link_type in (tarfile.SYMTYPE, tarfile.LNKTYPE):
        archive = tmp_path / f"link-{link_type}.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            info = tarfile.TarInfo("link")
            info.type = link_type
            info.linkname = "../../outside"
            tar.addfile(info)
        with pytest.raises(ResourceValidationError):
            extract_tar_to_temp(archive, tmp_path)
        assert not list(tmp_path.glob(".xarm-extract-*"))


def test_rejects_duplicate_file_entries(tmp_path: Path) -> None:
    archive = tmp_path / "dupe.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        _add_file(tar, "same.txt", b"one")
        _add_file(tar, "same.txt", b"two")
    with pytest.raises(ResourceValidationError):
        extract_tar_to_temp(archive, tmp_path)


def test_replace_directory_keeps_backup(tmp_path: Path) -> None:
    source = tmp_path / "new"
    destination = tmp_path / "old"
    source.mkdir()
    destination.mkdir()
    (source / "value.txt").write_text("new", encoding="utf-8")
    (destination / "value.txt").write_text("old", encoding="utf-8")
    backup = replace_directory(source, destination)
    assert (destination / "value.txt").read_text(encoding="utf-8") == "new"
    assert backup is not None
    assert (backup / "value.txt").read_text(encoding="utf-8") == "old"
    shutil.rmtree(backup)


def test_replace_directory_without_existing_destination(tmp_path: Path) -> None:
    source = tmp_path / "new"
    source.mkdir()
    (source / "value.txt").write_text("new", encoding="utf-8")
    assert replace_directory(source, tmp_path / "fresh") is None
    assert (tmp_path / "fresh" / "value.txt").read_text(encoding="utf-8") == "new"


def test_replace_requires_directory_source(tmp_path: Path) -> None:
    source = tmp_path / "file"
    source.write_text("x", encoding="utf-8")
    with pytest.raises(ResourceValidationError):
        replace_directory(source, tmp_path / "destination")
