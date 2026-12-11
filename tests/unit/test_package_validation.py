"""``PackageValidator`` 的单元测试。

多数用例用临时构造的小包；最后一个用例读取仓库里的真实固件/Studio 包
（存在才跑，不存在则跳过），确保结构与真实发布物一致。
"""

from __future__ import annotations

import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import PackageResolutionError, ResourceValidationError
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.firmware.package import (
    controller_member_names,
    read_declared_version,
    read_firmware_package_info,
)
from xarm_upgrader.upgrades.package_validation import PackageValidator, ResolvedPackage

ROOT = Path(__file__).resolve().parents[2]


def _device(**overrides: object) -> DeviceInfo:
    values: dict[str, object] = {
        "ip": "192.168.1.76",
        "arm_sn": "XS130512345678",
        "arm_model": ArmModel.XS1305,
        "controller_sn": "DG100022050L01",
        "controller_model": ControllerModel.DG1000,
        "architecture": Architecture.AARCH64,
        "axis_count": 7,
        "device_type": 7,
    }
    values.update(overrides)
    return DeviceInfo(**values)  # type: ignore[arg-type]


def _versions(**overrides: object) -> DeviceVersions:
    values: dict[str, object] = {
        "servo": tuple(
            AxisVersion(axis=axis, version=Version.parse("5.0.14")) for axis in range(1, 8)
        ),
        "end_io": Version.parse("3.1.6"),
        "safe": Version.parse("5.6.15"),
        "pwr": Version.parse("5.6.11"),
    }
    values.update(overrides)
    return DeviceVersions(**values)  # type: ignore[arg-type]


def _write_firmware_package(
    directory: Path,
    *,
    version: str = "2.8.2",
    arch: str = "aarch64",
    members: tuple[str, ...] | None = None,
    version_text: str | None = None,
) -> Path:
    """构造一个最小固件包。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"xarmcontroller-{arch}-{version}.tar.gz"
    names = members or (
        "xarmcontroller",
        "xarmcontroller/version.txt",
        "xarmcontroller/xarm7-type7-controller",
    )
    with tarfile.open(path, "w:gz") as archive:
        for name in names:
            if name == "xarmcontroller":
                info = tarfile.TarInfo(name)
                info.type = tarfile.DIRTYPE
                archive.addfile(info)
                continue
            if name == "xarmcontroller/version.txt":
                data = (version_text if version_text is not None else f"v{version}\n").encode()
            else:
                data = b"\x00" * 32
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


def _write_studio_package(
    directory: Path,
    *,
    version: str = "2.8.2",
    arch: str = "aarch64",
    outer_version: str | None = None,
    key_files: tuple[str, ...] | None = None,
) -> Path:
    """构造一个双层 Studio 包。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"xarmstudio-{arch}-{version}.tar.gz"
    names = key_files or (
        "xarm/software/python/bin/python",
        "xarm/software/xarmcore/xarmcore",
        "xarm/software/xarmdaemon/xarmdaemon",
        "xarm/software/xarmjedi/xarm_jedi.py",
    )
    inner_buffer = io.BytesIO()
    with tarfile.open(fileobj=inner_buffer, mode="w") as inner:
        for name in names:
            data = b"binary"
            info = tarfile.TarInfo(name)
            info.size = len(data)
            inner.addfile(info, io.BytesIO(data))
    inner_bytes = inner_buffer.getvalue()

    with tarfile.open(path, "w:gz") as outer:
        text = (outer_version if outer_version is not None else version).encode()
        info = tarfile.TarInfo("linux/version.txt")
        info.size = len(text)
        outer.addfile(info, io.BytesIO(text))
        info = tarfile.TarInfo("linux/xarm.tar.gz")
        info.size = len(inner_bytes)
        outer.addfile(info, io.BytesIO(inner_bytes))
    return path


# ---------------------------------------------------------------------------
# 固件
# ---------------------------------------------------------------------------


def test_firmware_resolves_and_verifies_contents(tmp_path: Path) -> None:
    _write_firmware_package(tmp_path / "packages" / "firmware")

    resolved = PackageValidator().resolve(
        UpgradeItemType.FIRMWARE,
        Version.parse("2.8.2"),
        device=_device(),
        versions=_versions(),
        package_root=tmp_path / "packages",
    )

    assert isinstance(resolved, ResolvedPackage)
    assert resolved.package.item is UpgradeItemType.FIRMWARE
    assert resolved.package.version.normalized == "2.8.2"
    assert resolved.package.sha256 is not None
    assert resolved.package.size_bytes == resolved.package.path.stat().st_size
    assert resolved.package.inspection is not None
    assert resolved.package.inspection.controller_member == "xarmcontroller/xarm7-type7-controller"
    assert "xarm7-type7-controller" in " ".join(resolved.notes)


def test_firmware_requires_device_type() -> None:
    """``device_type`` 缺失时不得按机型名猜测。"""
    with pytest.raises(PackageResolutionError) as caught:
        PackageValidator().resolve(
            UpgradeItemType.FIRMWARE,
            Version.parse("2.8.2"),
            device=_device(device_type=None),
            versions=_versions(),
            package_root=Path("packages"),
        )
    assert "device_type" in str(caught.value)


def test_truncated_firmware_package_is_a_validation_error(tmp_path: Path) -> None:
    """H30：截断 gzip 抛 EOFError 时必须包装成 ResourceValidationError。"""
    package = _write_firmware_package(tmp_path / "fw")
    package.write_bytes(package.read_bytes()[:64])

    with pytest.raises(ResourceValidationError, match="cannot read firmware package"):
        read_declared_version(package)
    with pytest.raises(ResourceValidationError):
        read_firmware_package_info(package, axis=7, device_type=7)


def test_firmware_version_mismatch_is_rejected(tmp_path: Path) -> None:
    """包名是 2.8.2 但 version.txt 写 2.9.0 → 拒绝（同名不同内容）。"""
    _write_firmware_package(
        tmp_path / "packages" / "firmware",
        version="2.8.2",
        version_text="v2.9.0\n",
    )

    with pytest.raises(ResourceValidationError) as caught:
        PackageValidator().resolve(
            UpgradeItemType.FIRMWARE,
            Version.parse("2.8.2"),
            device=_device(),
            versions=_versions(),
            package_root=tmp_path / "packages",
        )
    assert "declares version 2.9.0" in str(caught.value)


def test_firmware_missing_controller_binary_is_rejected(tmp_path: Path) -> None:
    _write_firmware_package(
        tmp_path / "packages" / "firmware",
        members=("xarmcontroller", "xarmcontroller/version.txt"),
    )

    with pytest.raises(ResourceValidationError) as caught:
        PackageValidator().resolve(
            UpgradeItemType.FIRMWARE,
            Version.parse("2.8.2"),
            device=_device(),
            versions=_versions(),
            package_root=tmp_path / "packages",
        )
    assert "no controller binary" in str(caught.value)


def test_firmware_missing_version_member_is_rejected(tmp_path: Path) -> None:
    _write_firmware_package(
        tmp_path / "packages" / "firmware",
        members=("xarmcontroller", "xarmcontroller/xarm7-type7-controller"),
    )

    with pytest.raises(ResourceValidationError) as caught:
        PackageValidator().resolve(
            UpgradeItemType.FIRMWARE,
            Version.parse("2.8.2"),
            device=_device(),
            versions=_versions(),
            package_root=tmp_path / "packages",
        )
    assert "version.txt" in str(caught.value)


def test_firmware_generic_controller_member_is_accepted(tmp_path: Path) -> None:
    """安装脚本的兜底名字 ``xArmController`` 也应通过。"""
    _write_firmware_package(
        tmp_path / "packages" / "firmware",
        members=("xarmcontroller", "xarmcontroller/version.txt", "xarmcontroller/xArmController"),
    )

    resolved = PackageValidator().resolve(
        UpgradeItemType.FIRMWARE,
        Version.parse("2.8.2"),
        device=_device(axis_count=6, device_type=6),
        versions=_versions(),
        package_root=tmp_path / "packages",
    )
    assert resolved.package.version.normalized == "2.8.2"


def test_firmware_architecture_mismatch_is_no_candidate(tmp_path: Path) -> None:
    _write_firmware_package(tmp_path / "packages" / "firmware", arch="x86_64")

    with pytest.raises(PackageResolutionError):
        PackageValidator().resolve(
            UpgradeItemType.FIRMWARE,
            Version.parse("2.8.2"),
            device=_device(),
            versions=_versions(),
            package_root=tmp_path / "packages",
        )


def test_firmware_filename_cannot_produce_two_candidates(tmp_path: Path) -> None:
    """固件包名同时编码架构与版本，同一组合最多一个匹配文件。

    这条测试记录一个结构性事实：``find_unique_package`` 的"多候选"分支
    对固件/Studio 实际上不可达（文件名正则完整匹配且含架构+版本）。
    多候选只对驱动板包成立，因为多个文件名可以共享同一版本号。
    """
    directory = tmp_path / "packages" / "firmware"
    first = _write_firmware_package(directory)
    # 追加一个只差后缀的副本：它不匹配文件名正则，因此被忽略，不算候选。
    (directory / "xarmcontroller-aarch64-2.8.2-copy.tar.gz").write_bytes(first.read_bytes())

    resolved = PackageValidator().resolve(
        UpgradeItemType.FIRMWARE,
        Version.parse("2.8.2"),
        device=_device(),
        versions=_versions(),
        package_root=tmp_path / "packages",
    )
    assert resolved.package.path == first


def test_driver_multiple_candidates_are_rejected(tmp_path: Path) -> None:
    """多候选只可能出现在驱动板包上：两个文件名共享同一版本号。"""
    root = tmp_path / "packages"
    _write_board_package(root, UpgradeItemType.SERVO, "ServoGD32F425App_V5.0.19_debug_20261103.bin")
    _write_board_package(root, UpgradeItemType.SERVO, "ServoGD32F425App_V5.0.19_debug_20261104.bin")

    with pytest.raises(PackageResolutionError) as caught:
        PackageValidator().resolve(
            UpgradeItemType.SERVO,
            Version.parse("5.0.19"),
            device=_device(),
            versions=_versions(),
            package_root=root,
        )
    assert "multiple" in str(caught.value)


# ---------------------------------------------------------------------------
# Studio
# ---------------------------------------------------------------------------


def test_studio_resolves_and_verifies_contents(tmp_path: Path) -> None:
    _write_studio_package(tmp_path / "packages" / "studio")

    resolved = PackageValidator().resolve(
        UpgradeItemType.STUDIO,
        Version.parse("2.8.2"),
        device=_device(),
        versions=_versions(),
        package_root=tmp_path / "packages",
    )

    assert resolved.package.version.normalized == "2.8.2"
    assert "xarmcore" in " ".join(resolved.notes)
    assert resolved.package.sha256 is not None
    assert resolved.package.inspection is not None
    assert "xarmcore" in dict(resolved.package.inspection.key_file_sizes)


def test_studio_declared_version_mismatch_is_rejected(tmp_path: Path) -> None:
    _write_studio_package(tmp_path / "packages" / "studio", outer_version="2.9.0")

    # 内容/版本问题在本地校验与设备感知解析中是同一类错误。
    with pytest.raises(ResourceValidationError) as caught:
        PackageValidator().resolve(
            UpgradeItemType.STUDIO,
            Version.parse("2.8.2"),
            device=_device(),
            versions=_versions(),
            package_root=tmp_path / "packages",
        )
    assert "declares version 2.9.0" in str(caught.value)


def test_studio_missing_key_file_is_rejected(tmp_path: Path) -> None:
    _write_studio_package(
        tmp_path / "packages" / "studio",
        key_files=("xarm/software/python/bin/python",),
    )

    with pytest.raises(ResourceValidationError):
        PackageValidator().resolve(
            UpgradeItemType.STUDIO,
            Version.parse("2.8.2"),
            device=_device(),
            versions=_versions(),
            package_root=tmp_path / "packages",
        )


def test_studio_architecture_mismatch_is_no_candidate(tmp_path: Path) -> None:
    _write_studio_package(tmp_path / "packages" / "studio", arch="x86_64")

    with pytest.raises(PackageResolutionError):
        PackageValidator().resolve(
            UpgradeItemType.STUDIO,
            Version.parse("2.8.2"),
            device=_device(),
            versions=_versions(),
            package_root=tmp_path / "packages",
        )


# ---------------------------------------------------------------------------
# 驱动板
# ---------------------------------------------------------------------------


def _write_board_package(root: Path, item: UpgradeItemType, name: str) -> Path:
    from xarm_upgrader.upgrades.drivers.package_rules import driver_package_directory

    directory = driver_package_directory(root, item)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"board-binary")
    return path


def test_driver_resolves_exact_version(tmp_path: Path) -> None:
    root = tmp_path / "packages"
    path = _write_board_package(
        root, UpgradeItemType.SERVO, "ServoGD32F425App_V5.0.19_debug_20261103.bin"
    )

    resolved = PackageValidator().resolve(
        UpgradeItemType.SERVO,
        Version.parse("5.0.19"),
        device=_device(),
        versions=_versions(),
        package_root=root,
    )

    assert resolved.package.path == path
    assert resolved.package.sha256 == hashlib.sha256(b"board-binary").hexdigest()
    assert resolved.package.size_bytes == len(b"board-binary")


def test_driver_version_not_available_blocks(tmp_path: Path) -> None:
    root = tmp_path / "packages"
    _write_board_package(root, UpgradeItemType.SAFE, "xArmSafeApp_V5.6.15_debug_20260506.bin")

    with pytest.raises(Exception) as caught:
        PackageValidator().resolve(
            UpgradeItemType.SAFE,
            Version.parse("5.6.15"),
            device=_device(),
            versions=DeviceVersions(),
            package_root=root,
        )
    assert "unavailable" in str(caught.value)


def test_unparseable_target_is_rejected() -> None:
    with pytest.raises(PackageResolutionError):
        PackageValidator().resolve(
            UpgradeItemType.SERVO,
            Version.try_parse("latest"),
            device=_device(),
            versions=_versions(),
            package_root=Path("packages"),
        )


# ---------------------------------------------------------------------------
# 真实包（存在才跑）
# ---------------------------------------------------------------------------


def test_real_firmware_package_passes_validation() -> None:
    archive = ROOT / "packages" / "firmware" / "xarmcontroller-aarch64-2.8.2.tar.gz"
    if not archive.is_file():
        pytest.skip("real firmware package is not present in this checkout")

    info = read_firmware_package_info(archive, axis=7, device_type=7)
    assert info.version.normalized == "2.8.2"
    assert info.controller_member == "xarmcontroller/xarm7-type7-controller"
    assert info.member_count > 0


def test_real_firmware_package_rejects_wrong_device_type() -> None:
    """真实包里只有 type5/6/9/12/7，没有 type99。"""
    archive = ROOT / "packages" / "firmware" / "xarmcontroller-aarch64-2.8.2.tar.gz"
    if not archive.is_file():
        pytest.skip("real firmware package is not present in this checkout")

    with pytest.raises(ResourceValidationError):
        read_firmware_package_info(archive, axis=7, device_type=99)


def test_real_studio_package_passes_validation() -> None:
    from xarm_upgrader.upgrades.studio.package import read_package_info

    archive = ROOT / "packages" / "studio" / "xarmstudio-aarch64-2.8.2.tar.gz"
    if not archive.is_file():
        pytest.skip("real studio package is not present in this checkout")

    info = read_package_info(archive)
    assert info.version == "2.8.2"
    assert set(info.key_file_sizes) == {
        "python",
        "xarmcore",
        "xarmdaemon",
        "xarmjedi",
    }


def test_controller_member_names_ordering() -> None:
    """优先级顺序与安装脚本判定顺序一致。"""
    assert controller_member_names(6, 6) == (
        "xarmcontroller/xarm6-type6-controller",
        "xarmcontroller/xarm6-controller",
        "xarmcontroller/xArmController",
    )


@pytest.mark.parametrize(("axis", "device_type"), [(0, 6), (6, 0), (-1, 6), (6, -1)])
def test_controller_member_names_rejects_non_positive(axis: int, device_type: int) -> None:
    with pytest.raises(ResourceValidationError):
        controller_member_names(axis, device_type)
