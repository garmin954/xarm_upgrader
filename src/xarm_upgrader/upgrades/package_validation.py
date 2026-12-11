"""统一的包校验 module：本地预检与设备感知解析共用一套规则。

这个模块取代原先分散在两处的实现。原先的 ``local_validation.py``
（设备连接前的 ``--check``）与 ``resolver.py``（设备连接后的计划装配）
已删除，调用方统一使用 ``PackageValidator``。

两种 scope 共享同一组内容校验函数（固件结构 / Studio 双层结构 / 版本一致），
以及同一份 SHA256 实现（``upgrades.package_rules.sha256_of``）。区别只在
scope：

* **device-free**：还不知道机型，只确认包目录、候选、自述版本；
* **device-aware**：拿到 ``DeviceInfo`` 后，额外校验固件机型二进制与唯一包。

错误词汇也按“内容问题 / 选择问题”收敛：

* 包损坏、版本不一致、关键文件缺失 → ``ResourceValidationError``；
* 没有候选、多个候选、目标版本不可解析、设备信息不足 →
  ``PackageResolutionError``。

两种 scope 对同一内容问题给出同一类异常，调用方不再因入口不同而看到不同
错误码。
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import PackageResolutionError, ResourceValidationError
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package, PackageInspection
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.drivers.package_rules import (
    DRIVER_ITEM_TYPES,
    current_versions_for,
    driver_package_directory,
    find_unique_board_package,
)
from xarm_upgrader.upgrades.firmware.package import (
    ensure_package_version_matches,
    read_declared_version,
    read_firmware_package_info,
)
from xarm_upgrader.upgrades.package_rules import (
    find_unique_package,
    iter_package_candidates,
    package_directory,
    parse_package_filename,
    sha256_of,
    validate_readable_package,
)
from xarm_upgrader.upgrades.studio.package import read_package_info

_ARM_TOOL_ARCHIVE = "arm_tool.tar.gz"


@dataclass(frozen=True, slots=True)
class LocalResourceReport:
    """Paths checked successfully and non-fatal warnings."""

    checked: tuple[Path, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ResolvedPackage:
    """解析结果：唯一包，以及校验过程中得到的可读说明。"""

    package: Package
    notes: tuple[str, ...] = ()


class PackageValidator:
    """包校验的唯一入口：本地 scope 与设备感知 scope。"""

    def validate(
        self,
        *,
        package_root: Path,
        enabled_items: tuple[UpgradeItemType, ...],
        target_for: Callable[[UpgradeItemType], Version],
        flash_tool_dir: Path,
    ) -> LocalResourceReport:
        """设备连接前的本地校验；只读本地文件，不打开连接。"""
        _ensure_directory(package_root, "package root")
        checked: list[Path] = [package_root]
        warnings: list[str] = []

        for item in enabled_items:
            target = target_for(item)
            # 驱动板使用带代际/机型子目录的路径（如 driver/servo/xarm1305），
            # 与选包规则保持一致；否则会把别的代际目录里的 BIN 算进候选。
            directory = (
                driver_package_directory(package_root, item)
                if item in DRIVER_ITEM_TYPES
                else package_directory(package_root, item)
            )
            _ensure_directory(directory, f"{item.value} package directory")
            candidates = iter_package_candidates(directory, item, target)
            if not candidates:
                raise ResourceValidationError(
                    f"no package for enabled module {item.value} version "
                    f"{target.normalized} under {directory}",
                    stage="resources",
                )
            checked.extend(candidates)
            counts: Counter[str | None] = Counter()
            for candidate in candidates:
                parsed = parse_package_filename(item, candidate.name)
                if parsed is not None:
                    architecture = (
                        None if parsed.architecture is None else parsed.architecture.value
                    )
                    counts[architecture] += 1
            for architecture, count in counts.items():
                if count > 1:
                    arch_label = architecture or "unqualified"
                    warnings.append(
                        f"{count} {item.value} candidates for architecture "
                        f"{arch_label}; package resolution will require manual disambiguation"
                    )

            # 固件与 Studio 的内容校验与设备无关（架构与版本都在文件名里），
            # 可以在连接设备之前完成；驱动板包需要设备信息，留到解析阶段。
            if item is UpgradeItemType.FIRMWARE:
                for candidate in candidates:
                    _validate_firmware(candidate, target, device=None)
            elif item is UpgradeItemType.STUDIO:
                for candidate in candidates:
                    _validate_studio(candidate, target)

        if set(enabled_items) & DRIVER_ITEM_TYPES:
            _ensure_directory(flash_tool_dir, "flash tool directory")
            tool_archive = flash_tool_dir / _ARM_TOOL_ARCHIVE
            _ensure_readable_file(tool_archive, "ARM flash tool archive")
            checked.extend((flash_tool_dir, tool_archive))

        return LocalResourceReport(
            checked=tuple(checked),
            warnings=tuple(warnings),
        )

    def resolve(
        self,
        item: UpgradeItemType,
        target: Version,
        *,
        device: DeviceInfo,
        versions: DeviceVersions,
        package_root: Path,
    ) -> ResolvedPackage:
        """设备感知 scope：解析唯一包并做内容校验。"""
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
        inspection = _validate_firmware(path, target, device=device)
        return ResolvedPackage(
            package=_with_digest(
                UpgradeItemType.FIRMWARE,
                inspection.declared_version,
                path,
                inspection,
            ),
            notes=(
                f"firmware archive contains {inspection.member_count} members; "
                f"controller binary is {inspection.controller_member}",
            ),
        )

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
        inspection = _validate_studio(path, target)
        return ResolvedPackage(
            package=_with_digest(
                UpgradeItemType.STUDIO,
                inspection.declared_version,
                path,
                inspection,
            ),
            notes=(
                "studio key files present: "
                + ", ".join(sorted(name for name, _ in inspection.key_file_sizes)),
            ),
        )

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
            notes=(
                f"board binary matched by exact version {package.version.normalized}; "
                f"current {', '.join(version.normalized for version in current)}",
            ),
        )


def _validate_firmware(
    path: Path,
    target: Version,
    *,
    device: DeviceInfo | None,
) -> PackageInspection:
    """固件内容校验；``device`` 为空时只校验自述版本。"""
    if device is None:
        declared = read_declared_version(path)
        if not declared.same_as(target):
            raise ResourceValidationError(
                f"firmware package {path} declares version {declared.normalized} "
                f"but the configured target is {target.normalized}",
                stage="resources",
            )
        return PackageInspection(declared_version=declared)

    if device.device_type is None:
        raise PackageResolutionError(
            "device_type was not read from the device; refusing to guess which "
            "controller binary belongs to this arm",
            stage="firmware_package",
        )
    info = read_firmware_package_info(
        path,
        axis=device.axis_count,
        device_type=device.device_type,
    )
    ensure_package_version_matches(info, target, path=path)
    return PackageInspection(
        declared_version=info.version,
        controller_member=info.controller_member,
        member_count=info.member_count,
    )


def _validate_studio(path: Path, target: Version) -> PackageInspection:
    """Studio 双层结构、关键文件与自述版本；本地与设备感知共用。"""
    info = read_package_info(path)
    declared = Version.try_parse(info.version)
    if not declared.is_parseable:
        raise ResourceValidationError(
            f"studio package {path} declares an unparseable version {info.version!r}",
            stage="studio_package",
        )
    if not declared.same_as(target):
        raise ResourceValidationError(
            f"studio package {path} declares version {declared.normalized} "
            f"but the configured target is {target.normalized}",
            stage="studio_package",
        )
    return PackageInspection(
        declared_version=declared,
        key_file_sizes=tuple(info.key_file_sizes.items()),
    )


def _with_digest(
    item: UpgradeItemType,
    version: Version,
    path: Path,
    inspection: PackageInspection,
) -> Package:
    """补齐 ``Package`` 的大小、SHA256 与已校验元数据。"""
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
        inspection=inspection,
    )


def _ensure_directory(path: Path, label: str) -> None:
    if not path.is_dir():
        raise ResourceValidationError(
            f"{label} is missing or not a directory: {path}",
            stage="resources",
        )


def _ensure_readable_file(path: Path, label: str) -> None:
    if path.is_symlink() or not path.is_file():
        raise ResourceValidationError(
            f"{label} is missing or not a regular file: {path}",
            stage="resources",
        )
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ResourceValidationError(
            f"cannot inspect {label} {path}: {exc}",
            stage="resources",
            cause=exc,
        ) from exc
    if size <= 0:
        raise ResourceValidationError(
            f"{label} is empty: {path}",
            stage="resources",
        )
    if not os.access(path, os.R_OK):
        raise ResourceValidationError(
            f"{label} is not readable: {path}",
            stage="resources",
        )


__all__ = [
    "LocalResourceReport",
    "PackageValidator",
    "ResolvedPackage",
]
