"""Studio 离线包结构读取的单元测试。

用合成 tar 验证：外层/内层结构、关键文件大小、版本读取、损坏包拒绝。
"""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from xarm_upgrader.domain.exceptions import ResourceValidationError
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.studio.package import (
    KEY_FILES,
    OUTER_INNER_MEMBER,
    OUTER_VERSION_MEMBER,
    StudioPackageInfo,
    read_package_info,
    validate_package_version,
)

KEY_SIZES = {
    "python": 11120,
    "xarmcore": 106907624,
    "xarmdaemon": 19247688,
    "xarmjedi": 18795,
}


def _inner_tar(
    *,
    sizes: dict[str, int] | None = None,
    extra: dict[str, bytes] | None = None,
) -> bytes:
    """构造内层 tar（未压缩，与生产包一致）。"""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, size in (sizes or KEY_SIZES).items():
            member_name = KEY_FILES[name][1]
            data = b"x" * min(size, 32)  # 实际写入小内容，但 tarinfo.size 用真实值
            info = tarfile.TarInfo(member_name)
            info.size = len(data)
            info.mode = 0o755
            archive.addfile(info, io.BytesIO(data))
        for name, data in (extra or {}).items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _outer_tar(
    *,
    version: str = "2.8.2",
    inner: bytes | None = None,
    version_size: int | None = None,
) -> bytes:
    """构造外层 tar。"""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        version_data = (version + "\n").encode()
        info = tarfile.TarInfo(OUTER_VERSION_MEMBER)
        info.size = len(version_data)
        archive.addfile(info, io.BytesIO(version_data))
        del version_size  # 仅用于可读性，保持签名稳定
        payload = inner if inner is not None else _inner_tar()
        inner_info = tarfile.TarInfo(OUTER_INNER_MEMBER)
        inner_info.size = len(payload)
        archive.addfile(inner_info, io.BytesIO(payload))
    return buffer.getvalue()


def _write(tmp_path: Path, data: bytes, name: str = "xarmstudio-aarch64-2.8.2.tar.gz") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_validate_package_version_returns_normalized_declared() -> None:
    info = StudioPackageInfo(version="2.8.2", key_file_sizes={})

    declared = validate_package_version(info, Version.parse("2.8.2"), Path("pkg.tar.gz"))

    assert declared.normalized == "2.8.2"


def test_validate_package_version_rejects_unparseable_version() -> None:
    info = StudioPackageInfo(version="*.*.*", key_file_sizes={})

    with pytest.raises(ResourceValidationError, match="unparseable"):
        validate_package_version(info, Version.parse("2.8.2"), Path("pkg.tar.gz"))


def test_reads_version_and_key_sizes(tmp_path: Path) -> None:
    info = read_package_info(_write(tmp_path, _outer_tar()))

    assert info.version == "2.8.2"
    assert set(info.key_file_sizes) == set(KEY_FILES)
    assert info.key_file_sizes["python"] == len(b"x" * 32)


def test_rejects_missing_inner_tar(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        data = b"2.8.2\n"
        info = tarfile.TarInfo(OUTER_VERSION_MEMBER)
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))

    with pytest.raises(ResourceValidationError, match=r"linux/xarm\.tar\.gz"):
        read_package_info(_write(tmp_path, buffer.getvalue()))


def test_rejects_missing_version_member(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        payload = _inner_tar()
        info = tarfile.TarInfo(OUTER_INNER_MEMBER)
        info.size = len(payload)
        archive.addfile(info, io.BytesIO(payload))

    with pytest.raises(ResourceValidationError, match=r"linux/version\.txt"):
        read_package_info(_write(tmp_path, buffer.getvalue()))


def test_rejects_missing_key_file(tmp_path: Path) -> None:
    sizes = {name: size for name, size in KEY_SIZES.items() if name != "xarmcore"}

    with pytest.raises(ResourceValidationError, match="key files"):
        read_package_info(_write(tmp_path, _outer_tar(inner=_inner_tar(sizes=sizes))))


def test_rejects_empty_version(tmp_path: Path) -> None:
    with pytest.raises(ResourceValidationError, match="empty"):
        read_package_info(_write(tmp_path, _outer_tar(version="")))


def test_rejects_non_tar_file(tmp_path: Path) -> None:
    with pytest.raises(ResourceValidationError, match="cannot read studio package"):
        read_package_info(_write(tmp_path, b"not a tar file"))


def test_rejects_truncated_gzip(tmp_path: Path) -> None:
    """H30：截断 gzip 抛 EOFError 时必须包装成 ResourceValidationError。"""
    data = _outer_tar()
    with pytest.raises(ResourceValidationError, match="cannot read studio package"):
        read_package_info(_write(tmp_path, data[:64]))


def test_rejects_missing_package(tmp_path: Path) -> None:
    with pytest.raises(ResourceValidationError, match="does not exist"):
        read_package_info(tmp_path / "missing.tar.gz")


def test_rejects_key_file_as_directory(tmp_path: Path) -> None:
    """关键文件是目录时必须拒绝，不能当作有效文件。"""
    inner = io.BytesIO()
    with tarfile.open(fileobj=inner, mode="w") as archive:
        for name in KEY_FILES:
            member_name = KEY_FILES[name][1]
            if name == "python":
                info = tarfile.TarInfo(member_name)
                info.type = tarfile.DIRTYPE
                archive.addfile(info)
            else:
                data = b"x"
                info = tarfile.TarInfo(member_name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))

    with pytest.raises(ResourceValidationError, match="not a regular file"):
        read_package_info(_write(tmp_path, _outer_tar(inner=inner.getvalue())))


def test_accepts_real_aarch64_package_layout() -> None:
    """若仓库内存在真实 Studio 包，读取应成功且版本为文件名中的版本。"""
    root = Path(__file__).resolve().parents[2]
    package = root / "packages/studio/xarmstudio-aarch64-2.8.2.tar.gz"
    if not package.is_file():
        pytest.skip("studio package is not present in this checkout")

    info = read_package_info(package)

    assert info.version == "2.8.2"
    assert info.key_file_sizes["python"] > 0
