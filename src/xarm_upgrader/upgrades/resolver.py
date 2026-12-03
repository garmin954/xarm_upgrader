"""PackageResolver：把"模块 + 目标版本 + 设备"解析为唯一 `Package`。

这是 Phase 2 的统一入口。此前散落在三处的选包逻辑各有自己的入口：

* 驱动板 → ``upgrades/drivers/package_rules.find_unique_board_package``
* 固件   → 只有安装器里的 ``check_package``，没有内容校验
* Studio → 只有安装器里的 ``read_package_info``，没有选包

本模块把它们收敛到一个类，并补上固件/Studio 的**包内容校验**，使
``UpgradePlan`` 在任何写操作之前就能拿到一个已验证的 `Package`。

解析顺序（任一失败立即抛异常，不继续）：

1. 模块合法且已启用；
2. 目标版本可解析；
3. 目录存在、包唯一匹配（零个或多个都拒绝）；
4. 包可读、非空；
5. 包内容与设备/版本一致；
6. 计算 SHA256 与大小，供报告留痕。

**不缓存**：重跑必须重新解析，不复用上一轮结果（AGENTS.md 规则 11）。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import PackageResolutionError
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.drivers.package_rules import (
    DRIVER_ITEM_TYPES,
    current_versions_for,
    find_unique_board_package,
)
from xarm_upgrader.upgrades.firmware.package import (
    ensure_package_version_matches,
    read_firmware_package_info,
)
from xarm_upgrader.upgrades.package_rules import (
    find_unique_package,
    package_directory,
    validate_readable_package,
)
from xarm_upgrader.upgrades.studio.package import read_package_info

#: 包内容校验通过的模块；用于报告与文档对齐。
CONTENT_VERIFIED_ITEMS: frozenset[UpgradeItemType] = frozenset(
    {
        UpgradeItemType.FIRMWARE,
        UpgradeItemType.STUDIO,
        *DRIVER_ITEM_TYPES,
    }
)


@dataclass(frozen=True, slots=True)
class ResolvedPackage:
    """解析结果：包本身 + 校验过程中得到的结构信息。"""

    package: Package
    #: 包内自述版本（固件/Studio 有；驱动包与文件名同源，为 ``None``）。
    declared_version: Version | None = None
    #: 校验过程中发现的可读说明，写入报告 warnings。
    notes: tuple[str, ...] = ()


class PackageResolver:
    """按模块解析唯一包并做内容校验。

    该类不做 I/O 连接，只读本地文件；设备信息仅用于选择正确的包。
    """

    def resolve(
        self,
        item: UpgradeItemType,
        target: Version,
        *,
        device: DeviceInfo,
        versions: DeviceVersions,
        package_root: Path,
    ) -> ResolvedPackage:
        """解析并校验一个模块的包。"""
        if not target.is_parseable:
            raise PackageResolutionError(
                f"target version {target.raw!r} for {item.value} is not parseable",
                stage="packages",
            )
        if item is UpgradeItemType.FIRMWARE:
            return self._resolve_firmware(target, device=device, package_root=package_root)
        if item is UpgradeItemType.STUDIO:
            return self._resolve_studio(target, device=device, package_root=package_root)
        if item in DRIVER_ITEM_TYPES:
            return self._resolve_driver(
                item,
                target,
                device=device,
                versions=versions,
                package_root=package_root,
            )
        raise PackageResolutionError(
            f"unsupported module {item.value}",
            stage="packages",
        )

    # ------------------------------------------------------------------
    # 固件
    # ------------------------------------------------------------------

    def _resolve_firmware(
        self,
        target: Version,
        *,
        device: DeviceInfo,
        package_root: Path,
    ) -> ResolvedPackage:
        if device.device_type is None:
            raise PackageResolutionError(
                "device_type was not read from the device; refusing to guess which "
                "controller binary belongs to this arm",
                stage="firmware_package",
            )
        directory = package_directory(package_root, UpgradeItemType.FIRMWARE)
        path = find_unique_package(
            directory,
            UpgradeItemType.FIRMWARE,
            target,
            architecture=device.architecture,
        )
        info = read_firmware_package_info(
            path,
            axis=device.axis_count,
            device_type=device.device_type,
        )
        ensure_package_version_matches(info, target, path=path)
        return ResolvedPackage(
            package=_with_digest(UpgradeItemType.FIRMWARE, info.version, path),
            declared_version=info.version,
            notes=(
                f"firmware archive contains {info.member_count} members; "
                f"controller binary is {info.controller_member}",
            ),
        )

    # ------------------------------------------------------------------
    # Studio
    # ------------------------------------------------------------------

    def _resolve_studio(
        self,
        target: Version,
        *,
        device: DeviceInfo,
        package_root: Path,
    ) -> ResolvedPackage:
        directory = package_directory(package_root, UpgradeItemType.STUDIO)
        path = find_unique_package(
            directory,
            UpgradeItemType.STUDIO,
            target,
            architecture=device.architecture,
        )
        info = read_package_info(path)
        declared = Version.try_parse(info.version)
        if not declared.is_parseable:
            raise PackageResolutionError(
                f"studio package {path} declares an unparseable version {info.version!r}",
                stage="studio_package",
            )
        if not declared.same_as(target):
            raise PackageResolutionError(
                f"studio package {path} declares version {declared.normalized} "
                f"but target is {target.normalized}; refusing to install",
                stage="studio_package",
            )
        return ResolvedPackage(
            package=_with_digest(UpgradeItemType.STUDIO, declared, path),
            declared_version=declared,
            notes=("studio key files present: " + ", ".join(sorted(info.key_file_sizes)),),
        )

    # ------------------------------------------------------------------
    # 驱动板
    # ------------------------------------------------------------------

    def _resolve_driver(
        self,
        item: UpgradeItemType,
        target: Version,
        *,
        device: DeviceInfo,
        versions: DeviceVersions,
        package_root: Path,
    ) -> ResolvedPackage:
        current = current_versions_for(versions, item)
        package = find_unique_board_package(
            package_root,
            item,
            device,
            target,
            current,
        )
        return ResolvedPackage(
            package=package,
            declared_version=package.version,
            notes=(
                f"board binary matched by exact version {package.version.normalized}; "
                f"current {', '.join(version.normalized for version in current)}",
            ),
        )


def _with_digest(item: UpgradeItemType, version: Version, path: Path) -> Package:
    """补齐 ``Package`` 的大小与 SHA256。"""
    validate_readable_package(path)
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise PackageResolutionError(
            f"cannot inspect package {path}: {exc}",
            stage="packages",
            cause=exc,
        ) from exc
    return Package(
        item=item,
        version=version,
        path=path,
        sha256=sha256_of(path),
        size_bytes=size,
    )


def sha256_of(path: Path) -> str:
    """流式计算文件 SHA256。"""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise PackageResolutionError(
            f"cannot hash package {path}: {exc}",
            stage="packages",
            cause=exc,
        ) from exc
    return digest.hexdigest()


__all__ = [
    "CONTENT_VERIFIED_ITEMS",
    "PackageResolver",
    "ResolvedPackage",
    "sha256_of",
]
