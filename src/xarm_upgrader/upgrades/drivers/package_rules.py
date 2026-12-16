"""驱动板 BIN 包选择规则。

按文件名前缀识别板卡，要求目标版本精确且唯一匹配；多候选或版本读不到时
阻断，不自动取最高版本、不按 SN 推断 major。只做本地判断，不连接设备、
不执行任何写操作。
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from xarm_upgrader.domain.enums.device import ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import (
    ArchitectureMismatchError,
    ConfigurationError,
    DeviceIdentityError,
    PackageResolutionError,
    VersionPolicyError,
)
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.policies.architecture import SUPPORTED_ARCHITECTURES
from xarm_upgrader.domain.policies.identity import (
    arm_model_from_sn,
    ensure_recognized_arm_model,
    is_lite6_controller,
    validate_controller_sn,
)
from xarm_upgrader.upgrades.package_rules import (
    find_unique_package,
    package_directory,
    parse_package_filename,
    sha256_of,
)

#: 驱动板模块；固件与 Studio 不走本模块的规则。
DRIVER_ITEM_TYPES: frozenset[UpgradeItemType] = frozenset(
    {
        UpgradeItemType.SERVO,
        UpgradeItemType.END_IO,
        UpgradeItemType.SAFE,
        UpgradeItemType.PWR,
    }
)

#: 机械臂侧驱动（随机械臂发布）：关节、末端板。
ROBOT_SIDE_ITEMS: frozenset[UpgradeItemType] = frozenset(
    {UpgradeItemType.SERVO, UpgradeItemType.END_IO}
)

#: 控制器侧驱动：安全板、电源板。
CONTROLLER_SIDE_ITEMS: frozenset[UpgradeItemType] = frozenset(
    {UpgradeItemType.SAFE, UpgradeItemType.PWR}
)

#: 板卡文件名前缀。关节在 Lite6 与 1305/850 两套配置里都是 ``ServoGD32F4``。
DRIVER_BOARD_PREFIX: dict[UpgradeItemType, str] = {
    UpgradeItemType.SERVO: "ServoGD32F4",
    UpgradeItemType.END_IO: "xArmEndIOApp",
    UpgradeItemType.SAFE: "xArmSafeApp",
    UpgradeItemType.PWR: "xArmPwrApp",
}

#: 模块子目录。机械臂侧只有 1305 代际；控制器侧对应 Lite6/Mini 控制器。
DRIVER_SUBDIRECTORY: dict[UpgradeItemType, str] = {
    UpgradeItemType.SERVO: "xarm1305",
    UpgradeItemType.END_IO: "xarm1305",
    UpgradeItemType.SAFE: "mini_controller",
    UpgradeItemType.PWR: "mini_controller",
}


def ensure_driver_item(item: UpgradeItemType) -> UpgradeItemType:
    """确认模块是四类驱动板之一，否则报配置错误。"""
    if item not in DRIVER_ITEM_TYPES:
        raise ConfigurationError(
            f"{item.value} is not a driver board module",
            stage="drivers",
        )
    return item


def board_prefix_for(item: UpgradeItemType) -> str:
    """返回板卡 BIN 文件名前缀。"""
    ensure_driver_item(item)
    return DRIVER_BOARD_PREFIX[item]


def matches_board_prefix(item: UpgradeItemType, filename: str) -> bool:
    """文件名是否以该板卡的固定前缀开头。

    只比较 basename，避免路径中的目录名意外命中。
    """
    return Path(filename).name.startswith(board_prefix_for(item))


def parse_board_version(item: UpgradeItemType, filename: str) -> Version | None:
    """从板卡文件名解析版本；不符合命名规则时返回 ``None``。

    要求 ``_V{major.minor.patch}_``，复用本项目的严格正则。
    """
    parsed = parse_package_filename(ensure_driver_item(item), filename)
    if parsed is None or not matches_board_prefix(item, filename):
        return None
    return parsed.version


def driver_package_directory(package_root: Path, item: UpgradeItemType) -> Path:
    """返回该模块的驱动包目录，如 ``packages/driver/servo/xarm1305``。

    子目录名是显式常量，不做递归兜底：目录结构不对时应该报"找不到包"，
    而不是从错误代际的目录里翻出一个 BIN 烧进去。
    """
    ensure_driver_item(item)
    return package_directory(package_root, item) / DRIVER_SUBDIRECTORY[item]


def ensure_device_side(item: UpgradeItemType, device: DeviceInfo) -> None:
    """按板卡所属侧校验设备身份。

    支持 aarch64 与 x86_64 的 DG1000 控制器。机械臂侧要求 SN 解析出的机型
    与设备快照一致且在支持范围内；控制器侧要求控制器 SN 有效。
    """
    ensure_driver_item(item)
    if device.architecture not in SUPPORTED_ARCHITECTURES:
        supported = ", ".join(sorted(item.value for item in SUPPORTED_ARCHITECTURES))
        raise ArchitectureMismatchError(
            f"driver flashing does not support {device.architecture.value}; "
            f"supported: {supported}",
            stage="drivers",
        )
    if device.controller_model is not ControllerModel.DG1000:
        raise DeviceIdentityError(
            f"unsupported controller model: {device.controller_model!r}",
            stage="drivers",
        )
    validate_controller_sn(device.controller_sn)
    if not is_lite6_controller(device.controller_sn):
        raise DeviceIdentityError(
            "controller SN does not identify a DG1000 controller",
            stage="drivers",
        )
    if item in ROBOT_SIDE_ITEMS:
        # 要求 SN 解析出的机型与设备快照一致，且代际在支持范围内。
        sn_model = arm_model_from_sn(device.arm_sn)
        ensure_recognized_arm_model(device.arm_model)
        if sn_model is not device.arm_model:
            raise DeviceIdentityError(
                f"arm SN {device.arm_sn!r} derives model {sn_model.value!r} "
                f"but the device reports {device.arm_model.value!r}",
                stage="drivers",
            )


def current_versions_for(
    versions: DeviceVersions,
    item: UpgradeItemType,
) -> tuple[Version, ...]:
    """取出该模块的当前版本。

    关节返回每个轴的版本，其它模块返回单一版本。
    """
    ensure_driver_item(item)
    if item is UpgradeItemType.SERVO:
        if not versions.servo:
            raise VersionPolicyError(
                "servo versions are unavailable; refusing to select a package",
                stage="drivers",
            )
        return tuple(axis.version for axis in versions.servo)
    version = versions.single_item_version(item)
    if version is None:
        raise VersionPolicyError(
            f"{item.value} version is unavailable; refusing to select a package",
            stage="drivers",
        )
    return (version,)


def ensure_same_major(
    current_versions: Sequence[Version],
    target: Version,
    *,
    item: UpgradeItemType,
) -> None:
    """要求目标包 major 与每一个当前版本 major 相同。

    跨 major 升级或降级一律阻断；当前版本不可解析时同样阻断，不按默认值
    继续。
    """
    if not target.is_parseable:
        raise VersionPolicyError(
            f"target version {target.raw!r} is not parseable",
            stage="drivers",
        )
    if not current_versions:
        raise VersionPolicyError(
            f"{item.value} current version is unavailable; refusing to select a package",
            stage="drivers",
        )
    target_major = target.major
    for current in current_versions:
        if not current.is_parseable:
            raise VersionPolicyError(
                f"{item.value} current version {current.raw!r} is not parseable; "
                "refusing to select a package",
                stage="drivers",
            )
        if current.major != target_major:
            raise VersionPolicyError(
                f"cross-major driver change is forbidden for {item.value}: "
                f"{current.normalized} -> {target.normalized}",
                stage="drivers",
            )


def find_unique_board_package(
    package_root: Path,
    item: UpgradeItemType,
    device: DeviceInfo,
    target: Version,
    current_versions: Sequence[Version],
) -> Package:
    """为一块驱动板找到唯一匹配的本地 BIN 包。

    顺序：模块校验 → 设备侧校验 → major 校验 → 精确版本唯一匹配 → 前缀校验。
    零个或多个候选都抛 ``PackageResolutionError``；绝不按目录顺序或版本
    高低替用户选择。
    """
    ensure_driver_item(item)
    ensure_device_side(item, device)
    ensure_same_major(current_versions, target, item=item)

    directory = driver_package_directory(package_root, item)
    path = find_unique_package(directory, item, target)
    if not matches_board_prefix(item, path.name):
        raise PackageResolutionError(
            f"{path.name} does not start with the {item.value} prefix "
            f"{DRIVER_BOARD_PREFIX[item]!r}",
            stage="drivers",
        )
    version = parse_board_version(item, path.name)
    if version is None:
        raise PackageResolutionError(
            f"cannot parse the {item.value} version from {path.name}",
            stage="drivers",
        )
    return Package(
        item=item,
        version=version,
        path=path,
        sha256=sha256_of(path),
        size_bytes=path.stat().st_size,
    )


__all__ = [
    "CONTROLLER_SIDE_ITEMS",
    "DRIVER_BOARD_PREFIX",
    "DRIVER_ITEM_TYPES",
    "DRIVER_SUBDIRECTORY",
    "ROBOT_SIDE_ITEMS",
    "board_prefix_for",
    "current_versions_for",
    "driver_package_directory",
    "ensure_device_side",
    "ensure_driver_item",
    "ensure_same_major",
    "find_unique_board_package",
    "matches_board_prefix",
    "parse_board_version",
    "sha256_of",
]
