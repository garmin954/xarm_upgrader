"""``CurrentVersionsCommand`` 的单元测试；不连接真实设备。"""

from __future__ import annotations

from typing import Any

from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.application.current_versions_command import (
    CurrentVersionsCommand,
    CurrentVersionsResult,
)
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.exceptions import (
    DeviceControlError,
    DeviceReadError,
    VerificationError,
)
from xarm_upgrader.domain.models.device import (
    AxisVersion,
    ControllerStatus,
    DeviceInfo,
    DeviceVersions,
    VersionReadResult,
)
from xarm_upgrader.domain.models.version import Version

IP = "192.168.1.76"


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeOutput:
    """记录 CO0 控制调用；可注入置高/恢复失败。"""

    def __init__(
        self,
        calls: list[str],
        *,
        set_error: Exception | None = None,
        restore_error: Exception | None = None,
    ) -> None:
        self._calls = calls
        self._set_error = set_error
        self._restore_error = restore_error

    def set_high(self) -> None:
        self._calls.append("co0.set_high")
        if self._set_error is not None:
            raise self._set_error

    def reopen(self) -> None:
        self._calls.append("co0.reopen")

    def restore(self) -> None:
        self._calls.append("co0.restore")
        if self._restore_error is not None:
            raise self._restore_error


def _identity() -> DeviceInfo:
    return DeviceInfo(
        ip=IP,
        arm_sn="XS130510D43A04",
        arm_model=ArmModel.XS1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=Architecture.AARCH64,
        axis_count=7,
        device_type=7,
    )


def _versions(*, studio: bool = True) -> DeviceVersions:
    return DeviceVersions(
        firmware=Version.parse("2.8.2"),
        studio=Version.parse("2.8.2") if studio else None,
        servo=tuple(
            AxisVersion(axis=axis, version=Version.parse("5.0.19")) for axis in range(1, 8)
        ),
        end_io=Version.parse("3.1.7"),
        safe=Version.parse("5.6.15"),
        pwr=Version.parse("5.6.11"),
    )


class FakeSession:
    """记录调用顺序的可控会话替身。"""

    def __init__(
        self,
        calls: list[str],
        *,
        outcomes: list[VersionReadResult | Exception] | None = None,
        studio: Version | Exception | None = None,
        status: ControllerStatus | None = None,
        motors: list[bool] | None = None,
        apply_writes: bool = True,
        output: FakeOutput | None = None,
        provide_output: bool = True,
        close_error: Exception | None = None,
        read_status_error: Exception | None = None,
        enable_write_error: Exception | None = None,
    ) -> None:
        self._calls = calls
        self._outcomes = list(outcomes or [VersionReadResult(versions=_versions())])
        self._studio = studio if studio is not None else Version.parse("2.8.2")
        self._status = status or ControllerStatus(state=4, mode=1, error_code=0, warn_code=0)
        self._motors = list(motors if motors is not None else [False] * 7)
        self._apply_writes = apply_writes
        self._output = output if output is not None else FakeOutput(calls)
        self._provide_output = provide_output
        self._close_error = close_error
        self._read_status_error = read_status_error
        self._enable_write_error = enable_write_error
        self.closed = False
        self.lock_acquired = False
        self.version_studio_flags: list[bool] = []

    @property
    def verification_output(self) -> Any | None:
        return self._output if self._provide_output else None

    def connect(self, timeout_s: float) -> None:
        del timeout_s
        self._calls.append("connect")

    def close(self) -> None:
        self._calls.append("close")
        self.closed = True
        if self._close_error is not None:
            raise self._close_error

    def read_architecture(self) -> Architecture:
        self._calls.append("read_architecture")
        return Architecture.AARCH64

    def read_identity(self) -> DeviceInfo:
        self._calls.append("read_identity")
        return _identity()

    def read_all_versions(self, *, include_studio: bool = True) -> VersionReadResult:
        self._calls.append(f"read_all_versions(include_studio={include_studio})")
        self.version_studio_flags.append(include_studio)
        if not self._outcomes:
            return VersionReadResult(versions=_versions(studio=False))
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def read_studio_version(self) -> Version:
        self._calls.append("read_studio_version")
        if isinstance(self._studio, Exception):
            raise self._studio
        return self._studio

    def read_controller_status(self) -> ControllerStatus:
        self._calls.append("read_controller_status")
        if self._read_status_error is not None:
            raise self._read_status_error
        return self._status

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        self._calls.append("read_motor_enable_states")
        return tuple(self._motors)

    def acquire_upgrade_lock(self) -> None:
        self._calls.append("acquire_upgrade_lock")
        self.lock_acquired = True

    def set_motor_enable(self, enable: bool) -> None:
        self._calls.append(f"motion_enable({enable})")
        if enable and self._enable_write_error is not None:
            raise self._enable_write_error
        if self._apply_writes:
            self._motors = [enable] * len(self._motors)
            if enable:
                self._status = ControllerStatus(
                    state=4,
                    mode=1,
                    error_code=0,
                    warn_code=0,
                )

    def set_arm_mode(self, mode: int) -> None:
        self._calls.append(f"set_mode({mode})")
        if self._apply_writes:
            self._status = ControllerStatus(
                state=self._status.state,
                mode=mode,
                error_code=self._status.error_code,
                warn_code=self._status.warn_code,
            )

    def set_arm_state(self, state: int) -> None:
        self._calls.append(f"set_state({state})")
        if self._apply_writes:
            self._status = ControllerStatus(
                state=state,
                mode=self._status.mode,
                error_code=self._status.error_code,
                warn_code=self._status.warn_code,
            )


class FakeFactory:
    def __init__(self, session: FakeSession) -> None:
        self.session = session
        self.opened: list[str] = []

    def open(self, ip: str, *, config: AppConfig) -> FakeSession:
        del config
        self.opened.append(ip)
        return self.session


def _command(
    session: FakeSession,
    *,
    clock: FakeClock | None = None,
    **kwargs: Any,
) -> CurrentVersionsCommand:
    clock = clock or FakeClock()
    return CurrentVersionsCommand(
        FakeFactory(session),
        clock=clock,
        sleep=clock.sleep,
        motor_state_timeout_s=kwargs.pop("motor_state_timeout_s", 1.0),
        state_timeout_s=kwargs.pop("state_timeout_s", 1.0),
        version_timeout_s=kwargs.pop("version_timeout_s", 1.0),
        poll_s=kwargs.pop("poll_s", 0.1),
        **kwargs,
    )


def test_read_only_success_does_not_write(app_config: AppConfig) -> None:
    calls: list[str] = []
    session = FakeSession(calls)

    result = _command(session).run([IP], app_config)

    assert result.succeeded is True
    assert result.devices[0].versions == _versions()
    assert result.devices[0].temporary_enable_used is False
    assert calls == [
        "connect",
        "read_architecture",
        "read_identity",
        "read_all_versions(include_studio=True)",
        "close",
    ]


def test_read_failure_without_confirmation_does_not_write(app_config: AppConfig) -> None:
    calls: list[str] = []
    session = FakeSession(
        calls,
        outcomes=[DeviceReadError("get_servo_version(1) failed with code 10", stage="sdk")],
    )

    result = _command(session).run([IP], app_config)

    device = result.devices[0]
    assert result.succeeded is False
    assert device.error_code is ErrorCode.DEVICE_READ_FAILED
    assert device.message is not None and "allow_temporary_enable" in device.message
    assert calls == [
        "connect",
        "read_architecture",
        "read_identity",
        "read_all_versions(include_studio=True)",
        "close",
    ]


def test_temporary_assist_reads_all_versions_and_restores(app_config: AppConfig) -> None:
    calls: list[str] = []
    session = FakeSession(
        calls,
        outcomes=[
            DeviceReadError("get_servo_version(1) failed with code 10", stage="sdk"),
            VersionReadResult(versions=_versions(studio=False)),
        ],
    )

    result = _command(session).run(
        [IP],
        app_config,
        allow_temporary_enable=True,
    )

    device = result.devices[0]
    assert result.succeeded is True
    assert device.versions == _versions()
    assert device.temporary_enable_used is True
    assert calls == [
        "connect",
        "read_architecture",
        "read_identity",
        "read_all_versions(include_studio=True)",
        "read_controller_status",
        "read_motor_enable_states",
        "acquire_upgrade_lock",
        "co0.set_high",
        "motion_enable(True)",
        "read_motor_enable_states",
        "set_mode(0)",
        "read_controller_status",
        "set_state(0)",
        "read_controller_status",
        "read_all_versions(include_studio=False)",
        "read_studio_version",
        "motion_enable(False)",
        "read_motor_enable_states",
        "co0.restore",
        "close",
    ]
    assert session.version_studio_flags == [True, False]


def test_already_enabled_skips_all_temporary_writes(app_config: AppConfig) -> None:
    calls: list[str] = []
    session = FakeSession(
        calls,
        outcomes=[
            DeviceReadError("get_servo_version(1) failed", stage="sdk"),
            VersionReadResult(versions=_versions()),
        ],
        motors=[True] * 7,
    )

    result = _command(session).run([IP], app_config, allow_temporary_enable=True)

    assert result.succeeded is True
    assert result.devices[0].temporary_enable_used is False
    assert "co0.set_high" not in calls
    assert "motion_enable(True)" not in calls
    assert "acquire_upgrade_lock" not in calls


def test_controller_error_refuses_temporary_writes(app_config: AppConfig) -> None:
    calls: list[str] = []
    session = FakeSession(
        calls,
        outcomes=[DeviceReadError("servo unavailable", stage="sdk")],
        status=ControllerStatus(state=4, mode=1, error_code=2, warn_code=0),
    )

    result = _command(session).run([IP], app_config, allow_temporary_enable=True)

    device = result.devices[0]
    assert device.error_code is ErrorCode.DEVICE_CONTROL_FAILED
    assert device.message is not None and "error_code=2" in device.message
    assert "co0.set_high" not in calls
    assert "motion_enable(True)" not in calls


def test_mixed_motor_states_refuse_temporary_writes(app_config: AppConfig) -> None:
    calls: list[str] = []
    session = FakeSession(
        calls,
        outcomes=[DeviceReadError("servo unavailable", stage="sdk")],
        motors=[True, False, False, False, False, False, False],
    )

    result = _command(session).run([IP], app_config, allow_temporary_enable=True)

    device = result.devices[0]
    assert device.error_code is ErrorCode.DEVICE_CONTROL_FAILED
    assert device.message is not None and "mixed" in device.message
    assert "co0.set_high" not in calls
    assert "motion_enable(True)" not in calls


def test_missing_co0_control_refuses_temporary_writes(app_config: AppConfig) -> None:
    calls: list[str] = []
    session = FakeSession(
        calls,
        outcomes=[DeviceReadError("servo unavailable", stage="sdk")],
        provide_output=False,
    )

    result = _command(session).run([IP], app_config, allow_temporary_enable=True)

    device = result.devices[0]
    assert device.error_code is ErrorCode.DEVICE_CONTROL_FAILED
    assert "CO0" in (device.message or "")
    assert "acquire_upgrade_lock" not in calls


def test_co0_set_failure_still_restores_and_skips_enable(app_config: AppConfig) -> None:
    calls: list[str] = []
    output = FakeOutput(calls, set_error=DeviceReadError("GPIO module abnormal", stage="co0"))
    session = FakeSession(
        calls,
        outcomes=[DeviceReadError("servo unavailable", stage="sdk")],
        output=output,
    )

    result = _command(session).run([IP], app_config, allow_temporary_enable=True)

    assert result.devices[0].error_code is ErrorCode.DEVICE_READ_FAILED
    assert calls.index("co0.set_high") < calls.index("co0.restore")
    assert "motion_enable(True)" not in calls


def test_motor_enable_timeout_still_disables_and_restores(app_config: AppConfig) -> None:
    calls: list[str] = []
    clock = FakeClock()
    session = FakeSession(
        calls,
        outcomes=[DeviceReadError("servo unavailable", stage="sdk")],
        apply_writes=False,
    )

    result = _command(session, clock=clock).run(
        [IP],
        app_config,
        allow_temporary_enable=True,
    )

    device = result.devices[0]
    assert device.error_code is ErrorCode.DEVICE_CONTROL_FAILED
    assert "motion_enable(True)" in calls
    assert "motion_enable(False)" in calls
    assert "co0.restore" in calls
    assert calls.index("motion_enable(False)") < calls.index("co0.restore")
    assert "read_studio_version" not in calls


def test_version_timeout_after_enable_restores_both(app_config: AppConfig) -> None:
    calls: list[str] = []
    clock = FakeClock()
    session = FakeSession(
        calls,
        outcomes=[
            DeviceReadError("servo unavailable", stage="sdk"),
            *[DeviceReadError("still unreadable", stage="sdk") for _ in range(20)],
        ],
    )

    result = _command(session, clock=clock).run(
        [IP],
        app_config,
        allow_temporary_enable=True,
    )

    device = result.devices[0]
    assert device.error_code is ErrorCode.DEVICE_READ_FAILED
    assert "motion_enable(False)" in calls
    assert "co0.restore" in calls


def test_restore_failure_is_reported_as_verification_error(app_config: AppConfig) -> None:
    calls: list[str] = []
    output = FakeOutput(
        calls,
        restore_error=VerificationError("CO0 could not be restored", stage="co0"),
    )
    session = FakeSession(
        calls,
        outcomes=[
            DeviceReadError("servo unavailable", stage="sdk"),
            VersionReadResult(versions=_versions(studio=False)),
        ],
        output=output,
    )

    result = _command(session).run([IP], app_config, allow_temporary_enable=True)

    device = result.devices[0]
    assert device.error_code is ErrorCode.VERIFICATION_FAILED
    assert device.message is not None and "restore failed" in device.message


def test_cancelled_before_start_does_not_connect(app_config: AppConfig) -> None:
    calls: list[str] = []
    session = FakeSession(calls)
    token = CancellationToken()
    token.cancel("test cancellation")

    result = _command(session).run([IP], app_config, cancellation=token)

    assert result.cancelled is True
    assert result.devices == ()
    assert calls == []


def test_cancellation_during_assist_restores_state(app_config: AppConfig) -> None:
    calls: list[str] = []
    token = CancellationToken()

    class CancellingSession(FakeSession):
        def set_arm_mode(self, mode: int) -> None:
            super().set_arm_mode(mode)
            token.cancel("operator cancelled")

    session = CancellingSession(
        calls,
        outcomes=[
            DeviceReadError("servo unavailable", stage="sdk"),
            VersionReadResult(versions=_versions(studio=False)),
        ],
    )

    result = _command(session).run(
        [IP],
        app_config,
        allow_temporary_enable=True,
        cancellation=token,
    )

    assert result.cancelled is True
    assert result.devices[0].error_code is ErrorCode.UPGRADE_CANCELLED
    assert "motion_enable(False)" in calls
    assert "co0.restore" in calls


def test_close_failure_is_reported_as_batch_warning(app_config: AppConfig) -> None:
    calls: list[str] = []
    session = FakeSession(
        calls,
        close_error=DeviceControlError("cannot release lock", stage="close"),
    )

    result = _command(session).run([IP], app_config)

    assert result.devices[0].succeeded is True
    assert result.warnings and "closing the session" in result.warnings[0]


def test_multiple_devices_continue_after_one_failure(app_config: AppConfig) -> None:
    calls: list[str] = []
    first = FakeSession(calls, outcomes=[DeviceReadError("bad", stage="sdk")])
    second = FakeSession(calls)

    class MultiFactory:
        def __init__(self) -> None:
            self.count = 0

        def open(self, ip: str, *, config: AppConfig) -> FakeSession:
            del ip, config
            self.count += 1
            return first if self.count == 1 else second

    command = CurrentVersionsCommand(
        MultiFactory(),
        clock=FakeClock(),
        sleep=FakeClock().sleep,
    )
    result = command.run(["192.168.1.1", "192.168.1.2"], app_config)

    assert [device.succeeded for device in result.devices] == [False, True]
    assert result.succeeded is False
    assert isinstance(result, CurrentVersionsResult)
