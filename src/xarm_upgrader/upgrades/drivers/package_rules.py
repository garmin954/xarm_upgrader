"""驱动板 BIN 包选择规则。

移植自 ``xarm_new_product_tool``：

* ``command/robot_test_cmd.py::select_board_file``（511-648）—— 按文件名前缀
  识别板卡、按版本 major 过滤、同类型多文件取最高版本；
* ``command/robot_test_cmd.py::check_version``（650-745）—— 手动选文件时的
  版本校验；
* ``config.py`` 的 ``Board1300`` / ``BoardLite6``（158-185）—— 板卡文件名
  前缀常量；
* ``robot_test_cmd.py:825-834, 871-873`` —— 机械臂侧取 robot 固件目录、
  控制器侧取 controller 固件目录。

**与旧项目的四处刻意差异**：

1. 旧代码在同类型有多个文件时**自动取最高版本**（``540``、``563``）；这里
   改为"必须唯一匹配，否则阻断"。多版本共存时由操作员删除多余文件，工具
   不得替用户做选择（AGENTS.md 禁止自动选择候选包）。
2. 旧代码在电源/安全版本读不到时**按控制盒 SN 推断 major**（``594-625``）；
   这里改为阻断。版本读不到说明设备状态未知，按 SN 猜一个 major 再烧写
   等于用未验证的信息决定写操作。
3. 旧代码只把"文件名对不上"当作跳过；这里额外要求候选文件**必须以该板卡
   的固定前缀开头**（前缀来自 ``config.py``），否则拒绝。
4. 旧代码依赖 ``distutils.StrictVersion`` 解析版本（3.12 已移除）；这里统一
   使用本项目的 ``Version``，沿用严格 ``\\d+\\.\\d+\\.\\d+`` 正则。

规则只做本地判断，不连接设备、不执行任何写操作。
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path

from xarm_upgrader.domain.enums.device import Architecture, ControllerModel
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

#: 板卡文件名前缀，逐字取自 ``config.py:158-185``。
#: 关节在 Lite6 与 1305/850 两套配置里都是 ``ServoGD32F4``。
DRIVER_BOARD_PREFIX: dict[UpgradeItemType, str] = {
    UpgradeItemType.SERVO: "ServoGD32F4",
    UpgradeItemType.END_IO: "xArmEndIOApp",
    UpgradeItemType.SAFE: "xArmSafeApp",
    UpgradeItemType.PWR: "xArmPwrApp",
}

#: 模块子目录，取自 ``docs/CONFIGURATION.md §3`` 的包目录树。
#: 机械臂侧对应生产 ``driver_firmware/robot/xArm1305_850``（本仓库初版只支持
#: 1305 代际）；控制器侧对应 ``driver_firmware/controller/Lite6_Mini_Controller``。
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
    """从板卡文件名解析版本；不符合板卡命名规则时返回 ``None``。

    旧代码用 ``file.split('_')[1][1:]``（``robot_test_cmd.py:539``），依赖
    ``XxxApp_V1.2.3_...`` 的固定形状，遇到 ``_V1.2`` 或版本段不足三段时会
    得到残缺值。这里复用本项目的严格正则，要求
    ``_V{major.minor.patch}_``。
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

    机械臂侧（关节、末端）要求机型在初版支持范围内；控制器侧（安全、电源）
    要求控制器 SN 有效且为 DG1000。两条路径都限定 aarch64 控制器：初版不
    实现 x86 路径（``DRIVER_FLASH.md §1``）。
    """
    ensure_driver_item(item)
    if device.architecture is not Architecture.AARCH64:
        raise ArchitectureMismatchError(
            f"driver flashing supports aarch64 controllers only, got {device.architecture.value}",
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
        # 机械臂侧包来自 robot 固件目录。旧工具按 SN 第 3-6 位选择目录
        # （`robot_test_cmd.py:825-827`，`int(sn[2:6]) >= 1305`）；这里要求
        # SN 解析出的机型与设备快照一致，且代际在初版范围内。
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

    关节是多轴模块，返回每个轴的版本；旧工具要求**所有轴**的 major 都与
    目标包一致（``robot_test_cmd.py:550-553``），因此这里保留全部轴。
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

    对应旧代码 ``551``、``575``、``600``、``628`` 的 major 比较。跨 major
    升级或降级一律阻断（AGENTS.md 规则 3）；当前版本不可解析时同样阻断，
    不按默认值继续。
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


def sha256_of(path: Path) -> str:
    """计算文件 SHA256，用于报告留痕；不参与包内容校验。"""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise PackageResolutionError(
            f"cannot hash package {path}: {exc}",
            stage="drivers",
            cause=exc,
        ) from exc
    return digest.hexdigest()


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
