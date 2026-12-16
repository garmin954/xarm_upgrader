"""``PreflightService.build_plan`` 的测试。

Phase 2 的验收标准是"可对 Mock 设备生成完整 UpgradePlan，不执行写操作"。
本文件用 :class:`tests.mocks.device_session.ReadOnlyDeviceSession` 覆盖：

* 固定顺序：Firmware → Studio → Servo → End IO → Safe → PWR；
* 每个模块的当前/目标版本、判定（SKIPPED / READY）与唯一包；
* rail 条件：架构不受支持、身份不一致、跨 major、版本读不到、包不唯一；
* 只读：任何上传、命令、重启、加锁调用都会让测试失败。
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from tests.mocks.device_session import ReadOnlyDeviceSession
from tests.support import (
    BASE_CONFIG,
    write_firmware_package,
    write_studio_package,
)
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import (
    ArchitectureMismatchError,
    ConfigurationError,
    DeviceIdentityError,
    DeviceReadError,
    PackageResolutionError,
    VerificationError,
    VersionPolicyError,
)
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version

IP = "192.168.1.76"
AXES = 7


def _planned(plan: UpgradePlan, item: UpgradeItemType) -> UpgradeItem:
    """测试专用查询：计划项缺失时直接失败，便于定位。"""
    return next(planned for planned in plan.items if planned.item is item)


def _device(**overrides: object) -> DeviceInfo:
    values: dict[str, object] = {
        "ip": IP,
        "arm_sn": "XS130512345678",
        "arm_model": ArmModel.XS1305,
        "controller_sn": "DG100022050L01",
        "controller_model": ControllerModel.DG1000,
        "architecture": Architecture.AARCH64,
        "axis_count": AXES,
        "device_type": 7,
    }
    values.update(overrides)
    return DeviceInfo(**values)  # type: ignore[arg-type]


def _servo(version: str, *, axes: int = AXES) -> tuple[AxisVersion, ...]:
    parsed = Version.parse(version)
    return tuple(AxisVersion(axis=axis, version=parsed) for axis in range(1, axes + 1))


def _outdated_versions() -> DeviceVersions:
    """六个模块都落后一个 patch，且 major 与配置目标一致。"""
    return DeviceVersions(
        firmware=Version.parse("2.7.110"),
        studio=Version.parse("2.7.9"),
        servo=_servo("5.0.14"),
        end_io=Version.parse("3.1.6"),
        safe=Version.parse("5.6.14"),
        pwr=Version.parse("5.6.10"),
    )


def _target_versions() -> DeviceVersions:
    """六个模块都已在配置目标版本上。"""
    return DeviceVersions(
        firmware=Version.parse("2.8.2"),
        studio=Version.parse("2.8.2"),
        servo=_servo("5.0.19"),
        end_io=Version.parse("3.1.7"),
        safe=Version.parse("5.6.15"),
        pwr=Version.parse("5.6.11"),
    )


def _session(
    versions: DeviceVersions,
    *,
    architecture: Architecture = Architecture.AARCH64,
    identity: DeviceInfo | None = None,
    output: object | None = None,
) -> ReadOnlyDeviceSession:
    return ReadOnlyDeviceSession(
        ip=IP,
        architecture=architecture,
        identity=identity if identity is not None else _device(),
        versions=versions,
        output=output,
    )


def _request(app_config: AppConfig) -> BatchRequest:
    return BatchRequest(ips=(IP,), config=app_config)


# ---------------------------------------------------------------------------
# 正常路径
# ---------------------------------------------------------------------------


def test_plan_contains_all_enabled_items_in_fixed_order(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    plan = PreflightService().build_plan(_session(_outdated_versions()), _request(app_config))

    assert [item.item.value for item in plan.items] == [
        "firmware",
        "studio",
        "servo",
        "end_io",
        "safe",
        "pwr",
    ]
    assert all(item.state is ModuleState.READY for item in plan.items)
    assert plan.requires_reboot is True
    assert plan.warnings == ()
    assert plan.device.arm_sn == "XS130512345678"


def test_every_ready_item_has_a_unique_verified_package(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    plan = PreflightService().build_plan(_session(_outdated_versions()), _request(app_config))

    for item in plan.items:
        assert item.package is not None, item.item.value
        assert item.package.item is item.item
        assert item.package.path.is_file()
        assert item.package.sha256 is not None and len(item.package.sha256) == 64
        assert item.package.size_bytes == item.package.path.stat().st_size


def test_all_modules_at_target_means_no_reboot(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    plan = PreflightService().build_plan(_session(_target_versions()), _request(app_config))

    assert all(item.state is ModuleState.SKIPPED for item in plan.items)
    assert plan.requires_reboot is False


def test_build_plan_warns_when_safe_and_pwr_minors_differ(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    """Safe/PWR 次版本不一致只提示、不阻断；比对的是升级后的生效版本。"""
    del resource_tree
    common = dataclasses.replace(
        app_config.common,
        enabled_items=(UpgradeItemType.SAFE,),
    )
    config = dataclasses.replace(app_config, common=common)
    # Safe 升到目标 5.6.15，PWR 未启用、保持设备当前 5.5.4；次版本 6 vs 5。
    versions = DeviceVersions(
        safe=Version.parse("5.6.14"),
        pwr=Version.parse("5.5.4"),
    )

    plan = PreflightService().build_plan(_session(versions), _request(config))

    assert _planned(plan, UpgradeItemType.SAFE).state is ModuleState.READY
    assert any("differ in major.minor" in warning for warning in plan.warnings)


def test_build_plan_does_not_warn_when_safe_and_pwr_share_minor(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    """同属 5.6.x 时不产生 Safe/PWR 配对警告。"""
    del resource_tree
    common = dataclasses.replace(
        app_config.common,
        enabled_items=(UpgradeItemType.SAFE,),
    )
    config = dataclasses.replace(app_config, common=common)
    versions = DeviceVersions(
        safe=Version.parse("5.6.14"),
        pwr=Version.parse("5.6.10"),
    )

    plan = PreflightService().build_plan(_session(versions), _request(config))

    assert plan.warnings == ()


@pytest.mark.parametrize(
    ("arm_sn", "arm_model", "axis_count", "device_type"),
    [
        ("XF130512345678", ArmModel.XF1305, 5, 5),
        ("XI130512345678", ArmModel.XI1305, 6, 6),
        ("XS130512345678", ArmModel.XS1305, 7, 7),
    ],
)
def test_build_plan_supports_all_official_1305_models(
    resource_tree: Path,
    app_config: AppConfig,
    arm_sn: str,
    arm_model: ArmModel,
    axis_count: int,
    device_type: int,
) -> None:
    """正式支持组合不再需要 allow_arm_models，计划直接 READY。"""
    del resource_tree
    common = dataclasses.replace(
        app_config.common,
        enabled_items=(UpgradeItemType.END_IO,),
    )
    config = dataclasses.replace(app_config, common=common)
    identity = _device(
        arm_sn=arm_sn,
        arm_model=arm_model,
        axis_count=axis_count,
        device_type=device_type,
    )
    session = _session(
        DeviceVersions(end_io=Version.parse("3.1.6")),
        identity=identity,
    )

    plan = PreflightService().build_plan(session, _request(config))

    assert _planned(plan, UpgradeItemType.END_IO).state is ModuleState.READY
    assert plan.warnings == ()


def test_skipped_module_does_not_need_a_package(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    """已达标模块不解析包，也不为它计算 171 MB Studio 包的哈希。"""
    del resource_tree
    versions = _outdated_versions()
    versions = DeviceVersions(
        firmware=Version.parse("2.8.2"),
        studio=versions.studio,
        servo=versions.servo,
        end_io=versions.end_io,
        safe=versions.safe,
        pwr=versions.pwr,
    )
    plan = PreflightService().build_plan(_session(versions), _request(app_config))

    firmware = _planned(plan, UpgradeItemType.FIRMWARE)
    assert firmware.state is ModuleState.SKIPPED
    assert firmware.package is None
    assert firmware.current_version == Version.parse("2.8.2")
    assert _planned(plan, UpgradeItemType.STUDIO).package is not None


def test_partial_skip_still_requires_reboot(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    versions = DeviceVersions(
        firmware=Version.parse("2.8.2"),
        studio=Version.parse("2.8.2"),
        servo=_servo("5.0.19"),
        end_io=Version.parse("3.1.7"),
        safe=Version.parse("5.6.15"),
        pwr=Version.parse("5.6.10"),
    )
    plan = PreflightService().build_plan(_session(versions), _request(app_config))

    assert _planned(plan, UpgradeItemType.PWR).state is ModuleState.READY
    assert plan.requires_reboot is True


def test_disabled_modules_are_not_in_the_plan(
    resource_tree: Path,
    tmp_path: Path,
) -> None:
    del resource_tree
    config_path = tmp_path / "firmware-only.ini"
    config_path.write_text(
        BASE_CONFIG.replace(
            "items = firmware,studio,servo,end_io,safe,pwr",
            "items = firmware,safe",
        ),
        encoding="utf-8",
    )
    config = load_config(config_path)
    plan = PreflightService().build_plan(_session(_outdated_versions()), _request(config))

    assert [item.item.value for item in plan.items] == ["firmware", "safe"]


def test_plan_order_does_not_follow_configuration_order(
    resource_tree: Path,
    tmp_path: Path,
) -> None:
    """配置即使写成逆序，计划仍按固定安全顺序排列。"""
    del resource_tree
    config_path = tmp_path / "reversed.ini"
    config_path.write_text(
        BASE_CONFIG.replace(
            "items = firmware,studio,servo,end_io,safe,pwr",
            "items = pwr,safe,end_io,servo,studio,firmware",
        ),
        encoding="utf-8",
    )
    config = load_config(config_path)
    plan = PreflightService().build_plan(_session(_outdated_versions()), _request(config))

    assert [item.item.value for item in plan.items] == [
        "firmware",
        "studio",
        "servo",
        "end_io",
        "safe",
        "pwr",
    ]


def test_plan_sorts_even_when_app_config_is_built_without_the_loader(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    """``AppConfig`` 是公开模型，调用方可能绕过加载器直接构造它。

    配置加载器会用 ``canonical_order`` 规范化 ``items``；计划层不能假设
    这一步一定发生过，否则一个直接构造的 ``AppConfig`` 就能让模块倒序执行。
    """
    del resource_tree
    unordered = dataclasses.replace(
        app_config,
        common=dataclasses.replace(
            app_config.common,
            enabled_items=(
                UpgradeItemType.PWR,
                UpgradeItemType.SAFE,
                UpgradeItemType.SERVO,
                UpgradeItemType.FIRMWARE,
            ),
        ),
    )
    plan = PreflightService().build_plan(_session(_outdated_versions()), _request(unordered))

    assert [item.item.value for item in plan.items] == ["firmware", "servo", "safe", "pwr"]


def test_duplicate_items_are_rejected_even_if_config_was_built_manually(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    duplicated = dataclasses.replace(
        app_config,
        common=dataclasses.replace(
            app_config.common,
            enabled_items=(UpgradeItemType.PWR, UpgradeItemType.PWR),
        ),
    )
    with pytest.raises(ConfigurationError):
        PreflightService().build_plan(_session(_outdated_versions()), _request(duplicated))


# ---------------------------------------------------------------------------
# Servo 多轴
# ---------------------------------------------------------------------------


def test_servo_is_ready_when_any_axis_differs(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    versions = _outdated_versions()
    axes = list(_servo("5.0.19"))
    axes[4] = AxisVersion(axis=5, version=Version.parse("5.0.14"))
    versions = DeviceVersions(
        firmware=versions.firmware,
        studio=versions.studio,
        servo=tuple(axes),
        end_io=versions.end_io,
        safe=versions.safe,
        pwr=versions.pwr,
    )
    plan = PreflightService().build_plan(_session(versions), _request(app_config))

    servo = _planned(plan, UpgradeItemType.SERVO)
    assert servo.state is ModuleState.READY
    assert servo.current_version is None, "轴版本不一致时不应挑一个代表值"
    assert [axis.axis for axis in servo.axis_versions] == list(range(1, AXES + 1))


def test_servo_is_skipped_only_when_every_axis_matches(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    plan = PreflightService().build_plan(_session(_target_versions()), _request(app_config))

    servo = _planned(plan, UpgradeItemType.SERVO)
    assert servo.state is ModuleState.SKIPPED
    assert servo.current_version == Version.parse("5.0.19")
    assert len(servo.axis_versions) == AXES


def test_plan_and_items_are_immutable(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    """计划生成后不得回写；执行结果走 ModuleRun / ModuleResult。"""
    del resource_tree
    plan = PreflightService().build_plan(_session(_target_versions()), _request(app_config))

    with pytest.raises(dataclasses.FrozenInstanceError):
        plan.requires_reboot = True  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        plan.items[0].state = ModuleState.FAILED  # type: ignore[misc]


def test_servo_cross_major_on_one_axis_blocks(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    axes = list(_servo("5.0.19"))
    axes[2] = AxisVersion(axis=3, version=Version.parse("4.9.9"))
    versions = DeviceVersions(
        firmware=Version.parse("2.8.2"),
        studio=Version.parse("2.8.2"),
        servo=tuple(axes),
        end_io=Version.parse("3.1.7"),
        safe=Version.parse("5.6.15"),
        pwr=Version.parse("5.6.11"),
    )
    with pytest.raises(VersionPolicyError) as caught:
        PreflightService().build_plan(_session(versions), _request(app_config))
    assert "cross-major" in str(caught.value)


def test_missing_servo_versions_block(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    versions = _outdated_versions()
    versions = DeviceVersions(
        firmware=versions.firmware,
        studio=versions.studio,
        servo=(),
        end_io=versions.end_io,
        safe=versions.safe,
        pwr=versions.pwr,
    )
    with pytest.raises(DeviceReadError):
        PreflightService().build_plan(_session(versions), _request(app_config))


def test_safe_only_plan_does_not_require_servo_versions(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    """只启用 Safe 时，servo/end_io 读不到不应阻断 Safe 计划。"""
    del resource_tree
    config = dataclasses.replace(
        app_config,
        common=dataclasses.replace(
            app_config.common,
            enabled_items=(UpgradeItemType.SAFE,),
        ),
    )
    versions = DeviceVersions(
        safe=Version.parse("5.6.14"),
        pwr=Version.parse("5.6.10"),
    )

    plan = PreflightService().build_plan(_session(versions), _request(config))

    assert [planned.item for planned in plan.items] == [UpgradeItemType.SAFE]
    assert plan.items[0].state is ModuleState.READY


# ---------------------------------------------------------------------------
# 阻断条件
# ---------------------------------------------------------------------------


def test_cross_major_firmware_blocks(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    versions = _outdated_versions()
    versions = DeviceVersions(
        firmware=Version.parse("1.9.9"),
        studio=versions.studio,
        servo=versions.servo,
        end_io=versions.end_io,
        safe=versions.safe,
        pwr=versions.pwr,
    )
    with pytest.raises(VersionPolicyError) as caught:
        PreflightService().build_plan(_session(versions), _request(app_config))
    assert caught.value.stage == "firmware"
    assert caught.value.device is not None
    assert caught.value.device.arm_sn == "XS130512345678"


def test_version_read_failure_after_identity_attaches_identity(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    """版本读取失败发生在身份读取之后，异常仍应携带已读到的身份。"""
    del resource_tree

    class FailingVersionsSession(ReadOnlyDeviceSession):
        def read_versions(self) -> DeviceVersions:
            self.calls.append("read_versions")
            raise DeviceReadError("get_servo_version(1) failed with code 10", stage="versions")

    session = FailingVersionsSession(
        ip=IP,
        architecture=Architecture.AARCH64,
        identity=_device(),
        versions=_outdated_versions(),
    )
    with pytest.raises(DeviceReadError) as caught:
        PreflightService().build_plan(session, _request(app_config))

    assert caught.value.device is not None
    assert caught.value.device.arm_model is ArmModel.XS1305
    assert caught.value.device.controller_sn == "DG100022050L01"


def test_missing_firmware_version_blocks(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    versions = _outdated_versions()
    versions = DeviceVersions(
        firmware=None,
        studio=versions.studio,
        servo=versions.servo,
        end_io=versions.end_io,
        safe=versions.safe,
        pwr=versions.pwr,
    )
    with pytest.raises(DeviceReadError):
        PreflightService().build_plan(_session(versions), _request(app_config))


def test_x86_architecture_is_accepted_and_selects_x86_packages(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    """x86_64 控制器使用 x86_64 固件/Studio 包，而不是被架构门禁拒绝。"""
    write_firmware_package(
        resource_tree / "packages" / "firmware" / "xarmcontroller-x86_64-2.8.2.tar.gz",
        architecture="x86_64",
    )
    write_studio_package(
        resource_tree / "packages" / "studio" / "xarmstudio-x86_64-2.8.2.tar.gz",
    )
    identity = _device(architecture=Architecture.X86_64)
    session = _session(
        _outdated_versions(),
        architecture=Architecture.X86_64,
        identity=identity,
    )

    plan = PreflightService().build_plan(session, _request(app_config))

    assert plan.device.architecture is Architecture.X86_64
    firmware = _planned(plan, UpgradeItemType.FIRMWARE)
    studio = _planned(plan, UpgradeItemType.STUDIO)
    assert firmware.package is not None and "x86_64" in firmware.package.path.name
    assert studio.package is not None and "x86_64" in studio.package.path.name
    assert session.calls == ["connect", "read_architecture", "read_identity", "read_versions"]


def test_identity_architecture_disagreement_blocks(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    session = _session(
        _outdated_versions(),
        identity=_device(architecture=Architecture.X86_64),
    )
    with pytest.raises(ArchitectureMismatchError) as caught:
        PreflightService().build_plan(session, _request(app_config))
    assert caught.value.code is ErrorCode.ARCHITECTURE_MISMATCH


def test_identity_from_another_ip_blocks(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    """身份快照来自别的 IP，说明读错了设备，不得继续。"""
    del resource_tree
    session = _session(
        _outdated_versions(),
        identity=_device(ip="192.168.1.99"),
    )
    with pytest.raises(DeviceIdentityError) as caught:
        PreflightService().build_plan(session, _request(app_config))
    assert caught.value.stage == "identity"


def test_invalid_arm_sn_blocks(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    session = _session(
        _outdated_versions(),
        identity=_device(arm_sn="XX000000000000"),
    )
    with pytest.raises(DeviceIdentityError):
        PreflightService().build_plan(session, _request(app_config))


def test_package_must_exist_before_any_write(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    (resource_tree / "packages/driver/safe/mini_controller").joinpath(
        "xArmSafeApp_V5.6.15_debug_20260506.bin"
    ).unlink()
    with pytest.raises(PackageResolutionError):
        PreflightService().build_plan(_session(_outdated_versions()), _request(app_config))


def test_firmware_package_version_mismatch_blocks(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    """设备声明固件 2.8.2，但包内 version.txt 写成 2.9.0。"""
    from tests.support import FIRMWARE_PACKAGE, write_firmware_package

    path = resource_tree / FIRMWARE_PACKAGE
    path.unlink()
    write_firmware_package(path, version="2.8.2")
    # 直接改包内 version.txt 内容，模拟"同名不同内容"。
    import io
    import tarfile

    with tarfile.open(path, "w:gz") as archive:
        directory = tarfile.TarInfo("xarmcontroller")
        directory.type = tarfile.DIRTYPE
        archive.addfile(directory)
        text = b"v2.9.0\n"
        info = tarfile.TarInfo("xarmcontroller/version.txt")
        info.size = len(text)
        archive.addfile(info, io.BytesIO(text))
        binary = b"\x00" * 64
        info = tarfile.TarInfo("xarmcontroller/xarm7-type7-controller")
        info.size = len(binary)
        archive.addfile(info, io.BytesIO(binary))

    with pytest.raises(Exception) as caught:
        PreflightService().build_plan(_session(_outdated_versions()), _request(app_config))
    assert "2.9.0" in str(caught.value)


# ---------------------------------------------------------------------------
# 只读
# ---------------------------------------------------------------------------


def test_plan_building_performs_reads_only(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    session = _session(_outdated_versions())
    PreflightService().build_plan(session, _request(app_config))

    assert session.calls == [
        "connect",
        "read_architecture",
        "read_identity",
        "read_versions",
    ]


def test_build_plan_does_not_acquire_the_device_lock(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    """设备锁在进入写操作阶段前才获取；计划阶段不得占用。"""
    del resource_tree
    session = _session(_outdated_versions())
    PreflightService().build_plan(session, _request(app_config))
    assert "acquire_upgrade_lock" not in session.calls


def test_plan_records_audit_notes_separately_from_warnings(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    """包结构信息属于审计记录（notes），不是警告。

    把"包里有 3 个成员"这类正常信息塞进 warnings，会训练操作员忽略
    warnings；真正的异常就没有人看了。
    """
    del resource_tree
    plan = PreflightService().build_plan(_session(_outdated_versions()), _request(app_config))

    assert plan.warnings == ()
    assert any("xarm7-type7-controller" in note for note in plan.notes)
    assert any(note.startswith("servo:") for note in plan.notes)


def test_targets_come_from_configuration(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    """计划里的目标版本必须来自配置，不是从包名反推。"""
    del resource_tree
    plan = PreflightService().build_plan(_session(_outdated_versions()), _request(app_config))
    for item in plan.items:
        assert item.target_version == app_config.target_for(item.item)


# ---------------------------------------------------------------------------
# 受控预检 CO0 辅助
# ---------------------------------------------------------------------------


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeCo0Output:
    def __init__(
        self,
        events: list[str],
        *,
        fail_restore: bool = False,
    ) -> None:
        self.events = events
        self.fail_restore = fail_restore

    def set_high(self) -> None:
        self.events.append("set_high")

    def reopen(self) -> None:
        self.events.append("reopen")

    def restore(self) -> None:
        self.events.append("restore")
        if self.fail_restore:
            raise VerificationError("restore failed", stage="verification-co0")


class Co0Session(ReadOnlyDeviceSession):
    def __init__(
        self,
        *,
        events: list[str],
        versions: DeviceVersions,
        output: object,
        failures: int = 0,
        fail_identity: bool = False,
    ) -> None:
        super().__init__(
            ip=IP,
            architecture=Architecture.AARCH64,
            identity=_device(),
            versions=versions,
            output=output,
        )
        self.events = events
        self.failures = failures
        self.fail_identity = fail_identity

    def connect(self, timeout_s: float) -> None:
        self.events.append("connect")
        super().connect(timeout_s)

    def read_architecture(self) -> Architecture:
        self.events.append("read_architecture")
        return super().read_architecture()

    def read_identity(self) -> DeviceInfo:
        self.events.append("read_identity")
        if self.fail_identity:
            raise DeviceReadError("identity read failed", stage="identity")
        return super().read_identity()

    def read_versions(self) -> DeviceVersions:
        self.events.append("read_versions")
        if self.failures > 0:
            self.failures -= 1
            raise DeviceReadError("servo code 10", stage="sdk")
        return super().read_versions()


def _co0_config(app_config: AppConfig) -> AppConfig:
    return dataclasses.replace(
        app_config,
        common=dataclasses.replace(app_config.common, preflight_co0=True),
    )


def test_preflight_co0_sets_high_before_identity_reopens_then_restores(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    events: list[str] = []
    output = FakeCo0Output(events)
    session = Co0Session(events=events, versions=_outdated_versions(), output=output)

    plan = PreflightService().build_plan(session, _request(_co0_config(app_config)))

    assert events == [
        "connect",
        "read_architecture",
        "set_high",
        "read_identity",
        "reopen",
        "read_versions",
        "restore",
    ]
    assert any("preflight CO0 assist enabled" in warning for warning in plan.warnings)


def test_preflight_co0_retries_versions_until_readable(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    events: list[str] = []
    output = FakeCo0Output(events)
    session = Co0Session(
        events=events,
        versions=_outdated_versions(),
        output=output,
        failures=1,
    )
    clock = FakeClock()

    plan = PreflightService(
        clock=clock,
        sleep=clock.sleep,
        co0_timeout_s=1.0,
        co0_poll_s=0.1,
    ).build_plan(session, _request(_co0_config(app_config)))

    assert events.count("read_versions") == 2
    assert events[-1] == "restore"
    assert len(plan.items) == 6


def test_preflight_co0_restores_when_identity_fails(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    events: list[str] = []
    output = FakeCo0Output(events)
    session = Co0Session(
        events=events,
        versions=_outdated_versions(),
        output=output,
        fail_identity=True,
    )

    with pytest.raises(DeviceReadError):
        PreflightService().build_plan(session, _request(_co0_config(app_config)))

    assert events == [
        "connect",
        "read_architecture",
        "set_high",
        "read_identity",
        "restore",
    ]
    assert "read_versions" not in events


def test_preflight_co0_restore_failure_blocks_the_plan(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    events: list[str] = []
    output = FakeCo0Output(events, fail_restore=True)
    session = Co0Session(events=events, versions=_outdated_versions(), output=output)

    with pytest.raises(VerificationError):
        PreflightService().build_plan(session, _request(_co0_config(app_config)))

    assert events[-1] == "restore"


def test_preflight_co0_disabled_never_touches_the_output(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    events: list[str] = []
    output = FakeCo0Output(events)
    session = Co0Session(events=events, versions=_outdated_versions(), output=output)

    PreflightService().build_plan(session, _request(app_config))

    assert events == [
        "connect",
        "read_architecture",
        "read_identity",
        "read_versions",
    ]


def test_preflight_co0_requires_an_output_control(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    session = _session(_outdated_versions(), output=None)

    with pytest.raises(ConfigurationError, match="does not provide CO0 output control"):
        PreflightService().build_plan(session, _request(_co0_config(app_config)))

    assert session.calls == ["connect", "read_architecture"]
