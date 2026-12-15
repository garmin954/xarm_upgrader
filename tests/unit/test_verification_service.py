"""``VerificationService`` 的重启后复检测试。

全部使用假会话；不连接设备、不重启。复检规则见 ``UPGRADE_FLOW.md §9``。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.support import RecordingProgressReporter
from xarm_upgrader.application.verification_service import VerificationService
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import (
    DeviceReadError,
    UpgradeCancelled,
    VerificationError,
)
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version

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


def _target_versions() -> DeviceVersions:
    return DeviceVersions(
        firmware=Version.parse("2.8.2"),
        studio=Version.parse("2.8.2"),
        servo=_servo("5.0.19"),
        end_io=Version.parse("3.1.7"),
        safe=Version.parse("5.6.15"),
        pwr=Version.parse("5.6.11"),
    )


class FakeSession:
    """注入复检读到的版本；记录使用了哪个读取入口。"""

    ip = IP

    def __init__(
        self,
        versions: DeviceVersions,
        *,
        strict_error: Exception | None = None,
    ) -> None:
        self._versions = versions
        self._strict_error = strict_error
        self.calls: list[str] = []

    def read_versions(self) -> DeviceVersions:
        self.calls.append("read_versions")
        return self._versions

    def read_strict_versions(self) -> DeviceVersions:
        self.calls.append("read_strict_versions")
        if self._strict_error is not None:
            raise self._strict_error
        return self._versions


def _item(
    item: UpgradeItemType,
    *,
    state: ModuleState,
    target: str = "5.0.19",
    current: str | None = "5.0.14",
) -> UpgradeItem:
    return UpgradeItem(
        item=item,
        target_version=Version.parse(target),
        current_version=Version.parse(current) if current is not None else None,
        state=state,
    )


def _plan(
    *items: UpgradeItem,
    versions: DeviceVersions | None = None,
) -> UpgradePlan:
    return UpgradePlan(
        device=_device(),
        items=tuple(items),
        versions=versions or _target_versions(),
    )


# ---------------------------------------------------------------------------
# 单值模块
# ---------------------------------------------------------------------------


def test_installed_module_matching_the_target_is_verified() -> None:
    session = FakeSession(_target_versions())
    plan = _plan(
        _item(UpgradeItemType.FIRMWARE, state=ModuleState.READY, target="2.8.2", current="2.7.110")
    )

    results = VerificationService().verify(session, plan)

    firmware = next(r for r in results if r.item is UpgradeItemType.FIRMWARE)
    assert firmware.state is ModuleState.VERIFIED
    assert firmware.verified_version == Version.parse("2.8.2")
    assert firmware.current_version == Version.parse("2.7.110")


def test_failed_verification_is_logged_as_warning() -> None:
    """模块级复检失败记 WARNING；唯一 ERROR 留给批次层的设备结果。"""
    reporter = RecordingProgressReporter()
    versions = _target_versions()
    versions = DeviceVersions(
        firmware=Version.parse("2.7.110"),
        studio=versions.studio,
        servo=versions.servo,
        end_io=versions.end_io,
        safe=versions.safe,
        pwr=versions.pwr,
    )
    session = FakeSession(versions)
    plan = _plan(
        _item(UpgradeItemType.FIRMWARE, state=ModuleState.READY, target="2.8.2", current="2.7.110")
    )

    VerificationService(reporter=reporter).verify(session, plan)

    assert any(
        record.module == "firmware"
        and record.level == "warning"
        and "verification failed" in record.message
        for record in reporter.records
    )
    assert all(record.level != "error" for record in reporter.records)


def test_installed_module_mismatch_fails() -> None:
    versions = _target_versions()
    versions = DeviceVersions(
        firmware=Version.parse("2.7.110"),
        studio=versions.studio,
        servo=versions.servo,
        end_io=versions.end_io,
        safe=versions.safe,
        pwr=versions.pwr,
    )
    session = FakeSession(versions)
    plan = _plan(
        _item(UpgradeItemType.FIRMWARE, state=ModuleState.READY, target="2.8.2", current="2.7.110")
    )

    results = VerificationService().verify(session, plan)

    firmware = next(r for r in results if r.item is UpgradeItemType.FIRMWARE)
    assert firmware.state is ModuleState.FAILED
    assert firmware.error_code is ErrorCode.VERIFICATION_FAILED
    assert "2.7.110" in (firmware.message or "")


def test_skipped_module_must_still_be_at_the_target() -> None:
    """跳过的模块升级前就在目标上；重启后变化说明有意外改动。"""
    versions = _target_versions()
    versions = DeviceVersions(
        firmware=Version.parse("2.7.110"),
        studio=versions.studio,
        servo=versions.servo,
        end_io=versions.end_io,
        safe=versions.safe,
        pwr=versions.pwr,
    )
    session = FakeSession(versions)
    plan = _plan(
        _item(UpgradeItemType.FIRMWARE, state=ModuleState.SKIPPED, target="2.8.2", current="2.8.2")
    )

    firmware = next(
        r for r in VerificationService().verify(session, plan) if r.item is UpgradeItemType.FIRMWARE
    )
    assert firmware.state is ModuleState.FAILED


def test_skipped_module_unchanged_is_reported_but_not_failed() -> None:
    session = FakeSession(_target_versions())
    plan = _plan(
        _item(UpgradeItemType.SAFE, state=ModuleState.SKIPPED, target="5.6.15", current="5.6.15")
    )

    safe = next(
        r for r in VerificationService().verify(session, plan) if r.item is UpgradeItemType.SAFE
    )
    assert safe.state is ModuleState.SKIPPED
    assert safe.verified_version == Version.parse("5.6.15")


def test_unreadable_version_after_reboot_fails() -> None:
    versions = DeviceVersions(studio=Version.parse("2.8.2"))
    session = FakeSession(versions)
    plan = _plan(
        _item(UpgradeItemType.SAFE, state=ModuleState.READY, target="5.6.15", current="5.6.14")
    )

    safe = next(
        r for r in VerificationService().verify(session, plan) if r.item is UpgradeItemType.SAFE
    )
    assert safe.state is ModuleState.FAILED
    assert "could not be read" in (safe.message or "")


def test_disabled_module_is_recorded_without_a_requirement() -> None:
    """禁用模块只记录当前版本；即使不等于目标也不失败。"""
    versions = _target_versions()
    versions = DeviceVersions(
        firmware=versions.firmware,
        studio=Version.parse("2.6.0"),
        servo=versions.servo,
        end_io=versions.end_io,
        safe=versions.safe,
        pwr=versions.pwr,
    )
    session = FakeSession(versions)
    plan = _plan(
        _item(UpgradeItemType.FIRMWARE, state=ModuleState.READY, target="2.8.2", current="2.7.110")
    )

    studio = next(
        r for r in VerificationService().verify(session, plan) if r.item is UpgradeItemType.STUDIO
    )
    assert studio.state is ModuleState.SKIPPED
    assert studio.current_version == Version.parse("2.6.0")
    assert studio.target_version is None
    assert "not enabled" in (studio.message or "")


# ---------------------------------------------------------------------------
# 读取入口
# ---------------------------------------------------------------------------


def test_studio_enabled_uses_strict_reads() -> None:
    session = FakeSession(_target_versions())
    plan = _plan(
        _item(UpgradeItemType.STUDIO, state=ModuleState.READY, target="2.8.2", current="2.7.9")
    )

    VerificationService().verify(session, plan)

    assert session.calls == ["read_strict_versions"]


def test_studio_disabled_uses_lenient_reads() -> None:
    """Studio 禁用时用非严格读取：一个禁用模块读不到不应让设备失败。"""
    session = FakeSession(_target_versions())
    plan = _plan(
        _item(UpgradeItemType.FIRMWARE, state=ModuleState.READY, target="2.8.2", current="2.7.110")
    )

    VerificationService().verify(session, plan)

    assert session.calls == ["read_versions"]


def test_strict_read_failure_propagates() -> None:
    session = FakeSession(
        _target_versions(),
        strict_error=DeviceReadError("studio unreachable", stage="versions"),
    )
    plan = _plan(
        _item(UpgradeItemType.STUDIO, state=ModuleState.READY, target="2.8.2", current="2.7.9")
    )

    with pytest.raises(DeviceReadError):
        VerificationService().verify(session, plan)


# ---------------------------------------------------------------------------
# Servo 多轴
# ---------------------------------------------------------------------------


def test_servo_verified_only_when_every_axis_matches() -> None:
    session = FakeSession(_target_versions())
    plan = _plan(
        UpgradeItem(
            item=UpgradeItemType.SERVO,
            target_version=Version.parse("5.0.19"),
            current_version=None,
            state=ModuleState.READY,
            axis_versions=_servo("5.0.14"),
        )
    )

    servo = next(
        r for r in VerificationService().verify(session, plan) if r.item is UpgradeItemType.SERVO
    )
    assert servo.state is ModuleState.VERIFIED
    assert servo.verified_version == Version.parse("5.0.19")
    assert servo.current_axis_versions == _servo("5.0.14")
    assert servo.verified_axis_versions == _servo("5.0.19")


def test_servo_one_axis_mismatch_fails_with_the_axis_number() -> None:
    axes = list(_servo("5.0.19"))
    axes[4] = AxisVersion(axis=5, version=Version.parse("5.0.14"))
    versions = _target_versions()
    versions = DeviceVersions(
        firmware=versions.firmware,
        studio=versions.studio,
        servo=tuple(axes),
        end_io=versions.end_io,
        safe=versions.safe,
        pwr=versions.pwr,
    )
    session = FakeSession(versions)
    plan = _plan(
        UpgradeItem(
            item=UpgradeItemType.SERVO,
            target_version=Version.parse("5.0.19"),
            current_version=None,
            state=ModuleState.READY,
            axis_versions=_servo("5.0.14"),
        )
    )

    servo = next(
        r for r in VerificationService().verify(session, plan) if r.item is UpgradeItemType.SERVO
    )
    assert servo.state is ModuleState.FAILED
    assert "axis 5=5.0.14" in (servo.message or "")
    assert servo.current_axis_versions == _servo("5.0.14")
    assert servo.verified_axis_versions == tuple(axes)


def test_servo_axis_coverage_mismatch_fails() -> None:
    versions = _target_versions()
    versions = DeviceVersions(
        firmware=versions.firmware,
        studio=versions.studio,
        servo=_servo("5.0.19", axes=6),
        end_io=versions.end_io,
        safe=versions.safe,
        pwr=versions.pwr,
    )
    session = FakeSession(versions)
    plan = _plan(
        UpgradeItem(
            item=UpgradeItemType.SERVO,
            target_version=Version.parse("5.0.19"),
            current_version=None,
            state=ModuleState.READY,
            axis_versions=_servo("5.0.14"),
        )
    )

    servo = next(
        r for r in VerificationService().verify(session, plan) if r.item is UpgradeItemType.SERVO
    )
    assert servo.state is ModuleState.FAILED
    assert "cover axes" in (servo.message or "")


def test_disabled_servo_records_axes_without_a_requirement() -> None:
    session = FakeSession(_target_versions())
    plan = _plan(
        _item(UpgradeItemType.FIRMWARE, state=ModuleState.READY, target="2.8.2", current="2.7.110")
    )

    servo = next(
        r for r in VerificationService().verify(session, plan) if r.item is UpgradeItemType.SERVO
    )
    assert servo.state is ModuleState.SKIPPED
    assert "axis 1=5.0.19" in (servo.message or "")
    assert servo.current_axis_versions == ()
    assert servo.verified_axis_versions == _servo("5.0.19")


# ---------------------------------------------------------------------------
# 输出顺序
# ---------------------------------------------------------------------------


def test_results_follow_the_fixed_order() -> None:
    session = FakeSession(_target_versions())
    plan = _plan(
        _item(UpgradeItemType.PWR, state=ModuleState.READY, target="5.6.11", current="5.6.10")
    )

    results = VerificationService().verify(session, plan)

    assert [result.item.value for result in results] == [
        "firmware",
        "studio",
        "servo",
        "end_io",
        "safe",
        "pwr",
    ]


def test_verify_does_not_reboot(tmp_path: Path) -> None:
    del tmp_path

    class NoRebootSession(FakeSession):
        def __getattr__(self, name: str):
            raise AssertionError(f"verification must not call session.{name}")

    session = NoRebootSession(_target_versions())
    plan = _plan(
        _item(UpgradeItemType.FIRMWARE, state=ModuleState.READY, target="2.8.2", current="2.7.110")
    )

    VerificationService().verify(session, plan)


# ---------------------------------------------------------------------------
# CO0 临时置高（重启后未使能时读取 servo/end_io）
# ---------------------------------------------------------------------------


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeOutputControl:
    def __init__(
        self,
        *,
        set_error: Exception | None = None,
        restore_error: Exception | None = None,
    ) -> None:
        self.calls: list[str] = []
        self._set_error = set_error
        self._restore_error = restore_error

    def set_high(self) -> None:
        self.calls.append("set_high")
        if self._set_error is not None:
            raise self._set_error

    def restore(self) -> None:
        self.calls.append("restore")
        if self._restore_error is not None:
            raise self._restore_error


class FlakySession(FakeSession):
    """前 ``failures`` 次读取抛 code 10，模拟未使能状态。"""

    def __init__(self, versions: DeviceVersions, *, failures: int = 1) -> None:
        super().__init__(versions)
        self.failures = failures

    def read_versions(self) -> DeviceVersions:
        self.calls.append("read_versions")
        if self.failures > 0:
            self.failures -= 1
            raise DeviceReadError("get_servo_version failed with code 10", stage="sdk")
        return self._versions


def _servo_plan() -> UpgradePlan:
    return _plan(
        _item(UpgradeItemType.SERVO, state=ModuleState.READY, target="5.0.19", current="5.0.14")
    )


def test_co0_high_retry_when_servo_unreadable() -> None:
    clock = FakeClock()
    session = FlakySession(_target_versions(), failures=1)
    control = FakeOutputControl()
    service = VerificationService(clock=clock, sleep=clock.sleep, co0_timeout_s=1.0)

    results = service.verify(session, _servo_plan(), output_control=control)

    servo = next(result for result in results if result.item is UpgradeItemType.SERVO)
    assert servo.state is ModuleState.VERIFIED
    assert control.calls == ["set_high", "restore"]
    assert session.calls.count("read_versions") == 2


def test_co0_not_used_when_first_read_succeeds() -> None:
    clock = FakeClock()
    session = FlakySession(_target_versions(), failures=0)
    control = FakeOutputControl()

    VerificationService(clock=clock, sleep=clock.sleep).verify(
        session, _servo_plan(), output_control=control
    )

    assert control.calls == []


def test_co0_not_used_when_plan_has_no_servo_or_end_io() -> None:
    clock = FakeClock()
    session = FlakySession(_target_versions(), failures=1)
    control = FakeOutputControl()
    plan = _plan(
        _item(UpgradeItemType.FIRMWARE, state=ModuleState.READY, target="2.8.2", current="2.7.110")
    )

    with pytest.raises(DeviceReadError):
        VerificationService(clock=clock, sleep=clock.sleep).verify(
            session, plan, output_control=control
        )

    assert control.calls == []


def test_cancellation_during_first_read_does_not_open_co0() -> None:
    """取消不是版本读取失败：不得为了重试而临时改动 CO0。"""
    clock = FakeClock()
    control = FakeOutputControl()

    class CancellingSession(FakeSession):
        def read_versions(self) -> DeviceVersions:
            raise UpgradeCancelled("operator pressed Ctrl+C", stage="verification")

    with pytest.raises(UpgradeCancelled):
        VerificationService(clock=clock, sleep=clock.sleep).verify(
            CancellingSession(_target_versions()), _servo_plan(), output_control=control
        )

    assert control.calls == []


def test_co0_set_high_failure_still_restores() -> None:
    clock = FakeClock()
    session = FlakySession(_target_versions(), failures=1)
    control = FakeOutputControl(set_error=DeviceReadError("cannot set CO0", stage="co0"))

    with pytest.raises(DeviceReadError, match="cannot set CO0"):
        VerificationService(clock=clock, sleep=clock.sleep).verify(
            session, _servo_plan(), output_control=control
        )

    assert control.calls == ["set_high", "restore"]


def test_co0_retry_timeout_restores() -> None:
    clock = FakeClock()
    session = FlakySession(_target_versions(), failures=10_000)
    control = FakeOutputControl()

    with pytest.raises(DeviceReadError):
        VerificationService(
            clock=clock,
            sleep=clock.sleep,
            co0_timeout_s=0.05,
            co0_poll_s=0.01,
        ).verify(session, _servo_plan(), output_control=control)

    assert control.calls == ["set_high", "restore"]


def test_co0_restore_failure_fails_verification() -> None:
    clock = FakeClock()
    session = FlakySession(_target_versions(), failures=1)
    control = FakeOutputControl(
        restore_error=VerificationError("CO0 could not be restored", stage="co0")
    )

    with pytest.raises(VerificationError, match="could not be restored"):
        VerificationService(clock=clock, sleep=clock.sleep).verify(
            session, _servo_plan(), output_control=control
        )

    assert control.calls == ["set_high", "restore"]
