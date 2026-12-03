"""Local resource checks and the device-preflight skeleton."""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import (
    ResourceValidationError,
    UpgradeNotImplementedError,
)
from xarm_upgrader.domain.models.upgrade import UpgradePlan
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.upgrades.drivers.package_rules import driver_package_directory
from xarm_upgrader.upgrades.firmware.package import read_declared_version
from xarm_upgrader.upgrades.package_rules import (
    iter_package_candidates,
    package_directory,
    parse_package_filename,
)
from xarm_upgrader.upgrades.studio.package import read_package_info

_DRIVER_ITEMS = frozenset(
    {
        UpgradeItemType.SERVO,
        UpgradeItemType.END_IO,
        UpgradeItemType.SAFE,
        UpgradeItemType.PWR,
    }
)
_ARM_TOOL_ARCHIVE = "arm_tool.tar.gz"


@dataclass(frozen=True, slots=True)
class LocalResourceReport:
    """Paths checked successfully and non-fatal warnings."""

    checked: tuple[Path, ...]
    warnings: tuple[str, ...]


class PreflightService:
    """Validate local resources, then build a per-device plan."""

    def validate_local_resources(self, config: AppConfig) -> LocalResourceReport:
        """Check local config resources without opening any device connection.

        This catches missing packages or tools before a batch starts, as
        required by docs/CONFIGURATION.md §7.

        它对每个启用的**非驱动**模块额外做包内容校验（固件包结构与自述版本、
        Studio 双层结构与关键文件）。驱动板包与设备相关（需要机型、控制器 SN、
        当前版本才能选包），本地预检只确认"目录里存在精确版本的候选"，真正的
        内容校验发生在设备连接后的 ``PackageResolver``。
        """
        package_root = config.paths.package_root
        _ensure_directory(package_root, "package root")
        checked: list[Path] = [package_root]
        warnings: list[str] = []

        for item in config.common.enabled_items:
            target = config.versions.target_for(item)
            # 驱动板使用带代际/机型子目录的路径（如 driver/servo/xarm1305），
            # 与选包规则保持一致；否则会把别的代际目录里的 BIN 算进候选。
            directory = (
                driver_package_directory(package_root, item)
                if item in _DRIVER_ITEMS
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
            # 可以在连接设备之前完成；驱动板包需要设备信息，留到包解析阶段。
            if item is UpgradeItemType.FIRMWARE:
                _check_firmware_package(candidates, target)
            elif item is UpgradeItemType.STUDIO:
                _check_studio_package(candidates, target)

        enabled = set(config.common.enabled_items)
        if enabled & _DRIVER_ITEMS:
            tool_dir = config.paths.flash_tool_dir
            _ensure_directory(tool_dir, "flash tool directory")
            tool_archive = tool_dir / _ARM_TOOL_ARCHIVE
            _ensure_readable_file(tool_archive, "ARM flash tool archive")
            checked.extend((tool_dir, tool_archive))

        return LocalResourceReport(
            checked=tuple(checked),
            warnings=tuple(warnings),
        )

    def build_plan(self, session: DeviceSession, request: BatchRequest) -> UpgradePlan:
        """Read identity/versions and create a plan; implemented in Phase 2."""
        raise UpgradeNotImplementedError(
            "device preflight and plan construction are not implemented in the "
            "Phase 1 skeleton; no identity or version data has been read",
            stage="preflight",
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


def _check_firmware_package(candidates: tuple[Path, ...], target: Version) -> None:
    """本地校验固件包结构与自述版本。

    预检阶段还不知道 ``device_type``，因此这里只检查"包内 ``version.txt``
    可读且与目标一致"；具体机型二进制在设备连接后由 ``PackageResolver``
    校验。结构损坏或不一致直接报错——传一个坏包上去毫无意义。

    校验通过不产生警告：正常结果不该出现在 warnings 里。
    """
    for candidate in candidates:
        declared = read_declared_version(candidate)
        if not declared.same_as(target):
            raise ResourceValidationError(
                f"firmware package {candidate} declares version {declared.normalized} "
                f"but the configured target is {target.normalized}",
                stage="resources",
            )


def _check_studio_package(candidates: tuple[Path, ...], target: Version) -> None:
    """本地校验 Studio 双层包结构与关键文件；自述版本必须与目标一致。"""
    for candidate in candidates:
        info = read_package_info(candidate)
        declared = Version.try_parse(info.version)
        if not declared.is_parseable:
            raise ResourceValidationError(
                f"studio package {candidate} declares an unparseable version {info.version!r}",
                stage="resources",
            )
        if not declared.same_as(target):
            raise ResourceValidationError(
                f"studio package {candidate} declares version {declared.normalized} "
                f"but the configured target is {target.normalized}",
                stage="resources",
            )
