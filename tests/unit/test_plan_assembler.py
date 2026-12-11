"""``PlanAssembler`` 的纯计划装配测试。

这些测试不创建设备会话：输入只有 ``DeviceSnapshot`` 和配置，包解析由
fake resolver 提供。这样计划规则（顺序、SKIP/READY、Servo 轴数、跨 major）
可以独立于设备 I/O 验证。
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from xarm_upgrader.application.models import DeviceSnapshot
from xarm_upgrader.application.plan_assembler import PlanAssembler
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import DeviceReadError, VersionPolicyError
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.package_validation import ResolvedPackage

IP = "192.168.1.76"
AXES = 7


def _device() -> DeviceInfo:
    return DeviceInfo(
        ip=IP,
        arm_sn="XS130512345678",
        arm_model=ArmModel.XS1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=Architecture.AARCH64,
        axis_count=AXES,
        device_type=7,
    )


def _servo(version: str, *, axes: int = AXES) -> tuple[AxisVersion, ...]:
    parsed = Version.parse(version)
    return tuple(AxisVersion(axis=axis, version=parsed) for axis in range(1, axes + 1))


def _outdated_versions() -> DeviceVersions:
    return DeviceVersions(
        firmware=Version.parse("2.7.110"),
        studio=Version.parse("2.7.9"),
        servo=_servo("5.0.14"),
        end_io=Version.parse("3.1.6"),
        safe=Version.parse("5.6.14"),
        pwr=Version.parse("5.6.10"),
    )


def _target_versions() -> DeviceVersions:
    return DeviceVersions(
        firmware=Version.parse("2.8.2"),
        studio=Version.parse("2.8.2"),
        servo=_servo("5.0.19"),
        end_io=Version.parse("3.1.7"),
        safe=Version.parse("5.6.15"),
        pwr=Version.parse("5.6.11"),
    )


def _snapshot(
    versions: DeviceVersions,
    *,
    warnings: tuple[str, ...] = (),
) -> DeviceSnapshot:
    return DeviceSnapshot(device=_device(), versions=versions, warnings=warnings)


class FakeResolver:
    """记录调用并返回目标版本的占位包，不读本地文件。"""

    def __init__(self) -> None:
        self.calls: list[UpgradeItemType] = []

    def resolve(
        self,
        item: UpgradeItemType,
        target: Version,
        *,
        device: DeviceInfo,
        versions: DeviceVersions,
        package_root: Path,
    ) -> ResolvedPackage:
        del device, versions, package_root
        self.calls.append(item)
        return ResolvedPackage(
            package=Package(item=item, version=target, path=Path(f"{item.value}.bin")),
            notes=(f"fake package for {item.value}",),
        )


def test_build_keeps_fixed_order_and_marks_outdated_modules_ready(
    app_config: AppConfig,
) -> None:
    resolver = FakeResolver()

    plan = PlanAssembler(resolver=resolver).build(  # type: ignore[arg-type]
        _snapshot(_outdated_versions()),
        app_config,
    )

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
    assert resolver.calls == [
        UpgradeItemType.FIRMWARE,
        UpgradeItemType.STUDIO,
        UpgradeItemType.SERVO,
        UpgradeItemType.END_IO,
        UpgradeItemType.SAFE,
        UpgradeItemType.PWR,
    ]
    assert any(note.startswith("firmware:") for note in plan.notes)


def test_build_skips_modules_already_at_target(app_config: AppConfig) -> None:
    resolver = FakeResolver()

    plan = PlanAssembler(resolver=resolver).build(  # type: ignore[arg-type]
        _snapshot(_target_versions()),
        app_config,
    )

    assert all(item.state is ModuleState.SKIPPED for item in plan.items)
    assert plan.requires_reboot is False
    assert resolver.calls == []


def test_build_logs_each_selected_package_path(
    app_config: AppConfig,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """计划阶段就要把实际选中的包路径写进日志，便于现场核对。"""
    with caplog.at_level(logging.INFO, logger="xarm_upgrader"):
        PlanAssembler(resolver=FakeResolver()).build(  # type: ignore[arg-type]
            _snapshot(_outdated_versions()),
            app_config,
        )

    messages = [record.getMessage() for record in caplog.records if record.name == "xarm_upgrader"]
    for item in ("firmware", "studio", "servo", "end_io", "safe", "pwr"):
        assert any(message.startswith(f"package selected: {item}.bin") for message in messages)
    assert "plan note: firmware: fake package for firmware" in messages


def test_build_keeps_snapshot_warnings(app_config: AppConfig) -> None:
    plan = PlanAssembler(resolver=FakeResolver()).build(  # type: ignore[arg-type]
        _snapshot(_outdated_versions(), warnings=("CO0 assist enabled",)),
        app_config,
    )

    assert "CO0 assist enabled" in plan.warnings


def test_build_rejects_partial_servo_axes(app_config: AppConfig) -> None:
    versions = _outdated_versions()
    versions = DeviceVersions(
        firmware=versions.firmware,
        studio=versions.studio,
        servo=_servo("5.0.14", axes=AXES - 1),
        end_io=versions.end_io,
        safe=versions.safe,
        pwr=versions.pwr,
    )

    with pytest.raises(DeviceReadError, match="cover 6 axes"):
        PlanAssembler(resolver=FakeResolver()).build(  # type: ignore[arg-type]
            _snapshot(versions),
            app_config,
        )


def test_build_rejects_cross_major_version(app_config: AppConfig) -> None:
    versions = _outdated_versions()
    versions = DeviceVersions(
        firmware=Version.parse("3.0.0"),
        studio=versions.studio,
        servo=versions.servo,
        end_io=versions.end_io,
        safe=versions.safe,
        pwr=versions.pwr,
    )

    with pytest.raises(VersionPolicyError, match="cross-major"):
        PlanAssembler(resolver=FakeResolver()).build(  # type: ignore[arg-type]
            _snapshot(versions),
            app_config,
        )
