"""驱动板 BIN 包选择规则测试。

全部为本地规则测试：不连接设备、不执行烧写、不读取真实驱动的协议内容。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import (
    ArchitectureMismatchError,
    ConfigurationError,
    DeviceIdentityError,
    PackageResolutionError,
    ResourceValidationError,
    VersionPolicyError,
)
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.drivers import find_unique_board_package as exported_find
from xarm_upgrader.upgrades.drivers.package_rules import (
    CONTROLLER_SIDE_ITEMS,
    DRIVER_BOARD_PREFIX,
    DRIVER_ITEM_TYPES,
    DRIVER_SUBDIRECTORY,
    ROBOT_SIDE_ITEMS,
    board_prefix_for,
    current_versions_for,
    driver_package_directory,
    ensure_device_side,
    ensure_driver_item,
    ensure_same_major,
    find_unique_board_package,
    matches_board_prefix,
    parse_board_version,
)
from xarm_upgrader.upgrades.package_rules import parse_package_filename

REAL_NAMES: dict[UpgradeItemType, str] = {
    UpgradeItemType.SERVO: "ServoGD32F425App_V5.0.19_debug_20261103.bin",
    UpgradeItemType.END_IO: "xArmEndIOApp_V3.1.7_debug_20260811.bin",
    UpgradeItemType.SAFE: "xArmSafeApp_V5.6.15_debug_20260506.bin",
    UpgradeItemType.PWR: "xArmPwrApp_V5.6.11_debug_20250703.bin",
}

REAL_VERSIONS: dict[UpgradeItemType, str] = {
    UpgradeItemType.SERVO: "5.0.19",
    UpgradeItemType.END_IO: "3.1.7",
    UpgradeItemType.SAFE: "5.6.15",
    UpgradeItemType.PWR: "5.6.11",
}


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


def _versions(item: UpgradeItemType, *raw: str) -> DeviceVersions:
    if item is UpgradeItemType.SERVO:
        return DeviceVersions(
            servo=tuple(
                AxisVersion(axis=index, version=Version.parse(value))
                for index, value in enumerate(raw, 1)
            )
        )
    return DeviceVersions(**{item.value: Version.parse(raw[0])})  # type: ignore[arg-type]


def _tree(tmp_path: Path, item: UpgradeItemType, *names: str) -> Path:
    directory = driver_package_directory(tmp_path, item)
    directory.mkdir(parents=True, exist_ok=True)
    for index, name in enumerate(names):
        (directory / name).write_bytes(f"payload-{index}".encode())
    return directory


def test_prefixes_match_old_config() -> None:
    """前缀逐字取自 ``config.py:158-185``。"""
    assert DRIVER_BOARD_PREFIX == {
        UpgradeItemType.SERVO: "ServoGD32F4",
        UpgradeItemType.END_IO: "xArmEndIOApp",
        UpgradeItemType.SAFE: "xArmSafeApp",
        UpgradeItemType.PWR: "xArmPwrApp",
    }


def test_prefix_consistency_with_filename_regex() -> None:
    """前缀常量与 ``upgrades/package_rules.py`` 的正则必须一致。

    两处各自维护前缀，任何一处改动都应让本测试失败，避免"能识别但永远
    匹配不到"的静默错配。
    """
    for item, prefix in DRIVER_BOARD_PREFIX.items():
        assert REAL_NAMES[item].startswith(prefix), (
            f"{item.value} prefix {prefix!r} does not match its real sample"
        )
        parsed = parse_package_filename(item, REAL_NAMES[item])
        assert parsed is not None, f"{REAL_NAMES[item]} does not match the {item.value} pattern"
        assert parsed.version.normalized == REAL_VERSIONS[item]


def test_item_and_side_partition() -> None:
    assert ROBOT_SIDE_ITEMS | CONTROLLER_SIDE_ITEMS == DRIVER_ITEM_TYPES
    assert not ROBOT_SIDE_ITEMS & CONTROLLER_SIDE_ITEMS
    assert UpgradeItemType.SERVO in ROBOT_SIDE_ITEMS
    assert UpgradeItemType.END_IO in ROBOT_SIDE_ITEMS
    assert UpgradeItemType.SAFE in CONTROLLER_SIDE_ITEMS
    assert UpgradeItemType.PWR in CONTROLLER_SIDE_ITEMS


@pytest.mark.parametrize("item", [UpgradeItemType.FIRMWARE, UpgradeItemType.STUDIO])
def test_non_driver_items_are_rejected(item: UpgradeItemType) -> None:
    with pytest.raises(ConfigurationError):
        ensure_driver_item(item)
    with pytest.raises(ConfigurationError):
        board_prefix_for(item)


@pytest.mark.parametrize("item", sorted(DRIVER_ITEM_TYPES, key=lambda value: value.value))
def test_parse_real_board_filenames(item: UpgradeItemType) -> None:
    version = parse_board_version(item, REAL_NAMES[item])
    assert version is not None
    assert version.normalized == REAL_VERSIONS[item]


def test_parse_rejects_foreign_prefix_and_malformed_names() -> None:
    assert parse_board_version(UpgradeItemType.SERVO, REAL_NAMES[UpgradeItemType.SAFE]) is None
    assert parse_board_version(UpgradeItemType.SERVO, "ServoGD32F425App_V5.0.bin") is None
    assert parse_board_version(UpgradeItemType.END_IO, "xArmEndIOApp_V3.1.bin") is None
    assert parse_board_version(UpgradeItemType.PWR, "xArmPwrApp_V5.bin") is None


def test_prefix_check_uses_basename_only() -> None:
    """只比较文件名，目录名里出现前缀不算匹配。"""
    assert matches_board_prefix(UpgradeItemType.SERVO, REAL_NAMES[UpgradeItemType.SERVO])
    assert not matches_board_prefix(
        UpgradeItemType.SERVO,
        "/tmp/ServoGD32F4_not_the_file/xArmSafeApp_V5.6.15_debug.bin",
    )


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (UpgradeItemType.SERVO, Path("packages/driver/servo/xarm1305")),
        (UpgradeItemType.END_IO, Path("packages/driver/end_io/xarm1305")),
        (UpgradeItemType.SAFE, Path("packages/driver/safe/mini_controller")),
        (UpgradeItemType.PWR, Path("packages/driver/power/mini_controller")),
    ],
)
def test_package_directory_layout(item: UpgradeItemType, expected: Path) -> None:
    assert driver_package_directory(Path("packages"), item) == expected
    assert DRIVER_SUBDIRECTORY[item] == expected.name


def test_device_side_accepts_dg1000_aarch64() -> None:
    for item in DRIVER_ITEM_TYPES:
        ensure_device_side(item, _device())


def test_device_side_rejects_x86() -> None:
    """初版只实现 ARM 路径，x86 在选包阶段就应阻断。"""
    with pytest.raises(ArchitectureMismatchError):
        ensure_device_side(
            UpgradeItemType.SERVO,
            _device(architecture=Architecture.X86_64),
        )


def test_device_side_rejects_sn_model_mismatch() -> None:
    """SN 推导出的机型与设备快照不一致时必须阻断。"""
    with pytest.raises(DeviceIdentityError):
        ensure_device_side(
            UpgradeItemType.SERVO,
            _device(arm_model=ArmModel.XI1305, arm_sn="XF130512345678"),
        )


def test_device_side_rejects_unsupported_generation() -> None:
    """初版只支持 1305 代际；其它代际不得默认兼容。"""
    with pytest.raises(DeviceIdentityError):
        ensure_device_side(
            UpgradeItemType.SERVO,
            _device(arm_sn="XS130612345678"),
        )


def test_device_side_rejects_placeholder_controller_sn() -> None:
    with pytest.raises(DeviceIdentityError):
        ensure_device_side(
            UpgradeItemType.SAFE,
            _device(controller_sn="XX0000ABC123"),
        )


def test_servo_current_versions_include_every_axis() -> None:
    versions = _versions(UpgradeItemType.SERVO, "5.0.19", "5.0.18")
    assert [
        version.normalized for version in current_versions_for(versions, UpgradeItemType.SERVO)
    ] == [
        "5.0.19",
        "5.0.18",
    ]


def test_missing_current_version_blocks() -> None:
    with pytest.raises(VersionPolicyError):
        current_versions_for(DeviceVersions(), UpgradeItemType.SERVO)
    with pytest.raises(VersionPolicyError):
        current_versions_for(DeviceVersions(), UpgradeItemType.SAFE)


def test_same_major_allows_upgrade_and_downgrade() -> None:
    ensure_same_major(
        (Version.parse("5.0.14"), Version.parse("5.0.18")),
        Version.parse("5.0.19"),
        item=UpgradeItemType.SERVO,
    )
    ensure_same_major(
        (Version.parse("5.0.20"),),
        Version.parse("5.0.19"),
        item=UpgradeItemType.SERVO,
    )


def test_cross_major_blocks_both_directions() -> None:
    with pytest.raises(VersionPolicyError):
        ensure_same_major(
            (Version.parse("4.0.23"),),
            Version.parse("5.0.19"),
            item=UpgradeItemType.SERVO,
        )
    with pytest.raises(VersionPolicyError):
        ensure_same_major(
            (Version.parse("6.0.0"),),
            Version.parse("5.0.19"),
            item=UpgradeItemType.PWR,
        )


def test_one_axis_with_wrong_major_blocks_every_axis() -> None:
    """旧工具要求所有关节轴 major 一致；一个轴不符即整包阻断。"""
    with pytest.raises(VersionPolicyError):
        ensure_same_major(
            (Version.parse("5.0.19"), Version.parse("4.0.23")),
            Version.parse("5.0.19"),
            item=UpgradeItemType.SERVO,
        )


def test_unparseable_current_or_target_blocks() -> None:
    with pytest.raises(VersionPolicyError):
        ensure_same_major(
            (Version.absent(),),
            Version.parse("5.0.19"),
            item=UpgradeItemType.SERVO,
        )
    with pytest.raises(VersionPolicyError):
        ensure_same_major(
            (Version.parse("5.0.19"),),
            Version.try_parse("latest"),
            item=UpgradeItemType.SERVO,
        )
    with pytest.raises(VersionPolicyError):
        ensure_same_major((), Version.parse("5.0.19"), item=UpgradeItemType.SERVO)


def test_find_unique_board_package_happy_path(tmp_path: Path) -> None:
    _tree(tmp_path, UpgradeItemType.SERVO, REAL_NAMES[UpgradeItemType.SERVO])
    package = find_unique_board_package(
        tmp_path,
        UpgradeItemType.SERVO,
        _device(),
        Version.parse("5.0.19"),
        current_versions_for(_versions(UpgradeItemType.SERVO, "5.0.14"), UpgradeItemType.SERVO),
    )
    expected = (
        driver_package_directory(tmp_path, UpgradeItemType.SERVO)
        / REAL_NAMES[UpgradeItemType.SERVO]
    )
    assert package.path == expected
    assert package.item is UpgradeItemType.SERVO
    assert package.version.normalized == "5.0.19"
    assert package.size_bytes == expected.stat().st_size
    assert package.sha256 == hashlib.sha256(expected.read_bytes()).hexdigest()


def test_find_unique_board_package_does_not_pick_highest_version(tmp_path: Path) -> None:
    """旧代码在多个同类型文件里取最高版本；这里只做精确匹配。

    目录里同时有 5.0.14 与 5.0.19 时，目标 5.0.19 唯一命中；目标 5.0.20
    则直接失败，**不会**回退到目录中的最高版本。
    """
    _tree(
        tmp_path,
        UpgradeItemType.SERVO,
        "ServoGD32F425App_V5.0.14_debug_20251128.bin",
        REAL_NAMES[UpgradeItemType.SERVO],
    )
    device = _device()
    current = current_versions_for(
        _versions(UpgradeItemType.SERVO, "5.0.14"), UpgradeItemType.SERVO
    )

    package = find_unique_board_package(
        tmp_path, UpgradeItemType.SERVO, device, Version.parse("5.0.19"), current
    )
    assert package.version.normalized == "5.0.19"

    with pytest.raises(PackageResolutionError):
        find_unique_board_package(
            tmp_path, UpgradeItemType.SERVO, device, Version.parse("5.0.20"), current
        )


def test_find_unique_board_package_rejects_duplicate_versions(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        UpgradeItemType.SERVO,
        REAL_NAMES[UpgradeItemType.SERVO],
        "ServoGD32F425App_V5.0.19_debug_20261104.bin",
    )
    with pytest.raises(PackageResolutionError) as caught:
        find_unique_board_package(
            tmp_path,
            UpgradeItemType.SERVO,
            _device(),
            Version.parse("5.0.19"),
            current_versions_for(_versions(UpgradeItemType.SERVO, "5.0.19"), UpgradeItemType.SERVO),
        )
    assert "multiple" in str(caught.value)


def test_find_unique_board_package_missing_directory(tmp_path: Path) -> None:
    with pytest.raises(ResourceValidationError):
        find_unique_board_package(
            tmp_path,
            UpgradeItemType.SAFE,
            _device(),
            Version.parse("5.6.15"),
            (Version.parse("5.6.15"),),
        )


def test_find_unique_board_package_blocks_cross_major_before_listing(tmp_path: Path) -> None:
    """major 不符时即便目录里有目标包也不能选。"""
    _tree(
        tmp_path,
        UpgradeItemType.PWR,
        "xArmPwrApp_V6.0.0_debug_20260101.bin",
    )
    with pytest.raises(VersionPolicyError):
        find_unique_board_package(
            tmp_path,
            UpgradeItemType.PWR,
            _device(),
            Version.parse("6.0.0"),
            (Version.parse("5.6.11"),),
        )


def test_find_unique_board_package_ignores_other_side_directory(tmp_path: Path) -> None:
    """机械臂侧与控制器侧目录互不串用。"""
    _tree(tmp_path, UpgradeItemType.SERVO, REAL_NAMES[UpgradeItemType.SERVO])
    with pytest.raises(ResourceValidationError):
        find_unique_board_package(
            tmp_path,
            UpgradeItemType.PWR,
            _device(),
            Version.parse("5.6.11"),
            (Version.parse("5.6.11"),),
        )


def test_public_exports_are_importable() -> None:
    """``upgrades.drivers`` 导出的选包入口必须与模块内一致。"""
    assert exported_find is find_unique_board_package
