"""``StudioService`` 的单元测试。

验证 Studio 服务进程停止、启动与版本恢复轮询：顺序、安全门禁、结构化结果
状态与错误码；全程不重启控制器。
"""

from __future__ import annotations

import pytest

from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.exceptions import (
    ConfigurationError,
    DeviceReadError,
    RemoteCommandError,
)
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.studio import (
    REMOTE_START_LOG,
    REMOTE_START_SCRIPT,
    STUDIO_RESTART_TIMEOUT_S,
    StudioRestartResult,
    StudioService,
)


class RestartClock:
    """推进虚拟时间的时钟，便于验证重试次数与等待时长。"""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class RestartSession:
    """记录重启命令；可模拟启动脚本缺失、停止异常、启动失败与命令异常。"""

    def __init__(
        self,
        *,
        start_script_present: bool = True,
        stop_raises: bool = False,
        start_result: RemoteCommandResult | None = None,
        check_result: RemoteCommandResult | None = None,
    ) -> None:
        self._start_script_present = start_script_present
        self._stop_raises = stop_raises
        self._start_result = start_result or RemoteCommandResult(0, stdout="4321\n")
        self._check_result = check_result
        self.commands: list[tuple[str, bool]] = []

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        del timeout_s
        self.commands.append((command, sudo))
        if command.startswith(f"test -f {REMOTE_START_SCRIPT}"):
            if self._check_result is not None:
                return self._check_result
            return RemoteCommandResult(
                0,
                stdout="present\n" if self._start_script_present else "absent\n",
            )
        if command.startswith("NAME="):
            if self._stop_raises:
                raise RemoteCommandError("stop command unavailable", stage="stop_studio")
            return RemoteCommandResult(0)
        if "nohup sh" in command:
            return self._start_result
        return RemoteCommandResult(0)


class StudioReader:
    """按脚本返回 Studio 版本或异常。"""

    def __init__(self, outcomes: list[Version | BaseException]) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0

    def __call__(self) -> Version:
        self.calls += 1
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _restart_service(clock: RestartClock | None = None) -> StudioService:
    active = clock or RestartClock()
    return StudioService(
        clock=active,
        sleep=active.sleep,
        restart_timeout_s=1.0,
        restart_poll_s=0.5,
    )


def test_restart_service_stops_then_starts_and_verifies_version() -> None:
    device = RestartSession()
    clock = RestartClock()
    reader = StudioReader(
        [
            Version.parse("2.8.2"),
            DeviceReadError("studio not ready yet", stage="versions"),
            Version.parse("2.8.2"),
        ]
    )

    result = _restart_service(clock).restart(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
    )

    assert isinstance(result, StudioRestartResult)
    assert result.succeeded is True
    assert result.error_code is None
    assert result.failure_step is None
    assert result.reason is None
    assert result.version_matched is True
    assert result.version_before == Version.parse("2.8.2")
    assert result.version_after == Version.parse("2.8.2")
    assert result.stop_message == "stopped"
    assert result.start_pid == "4321"
    assert result.read_attempts == 2
    assert result.waited_s == 0.5
    assert [step.name for step in result.steps] == [
        "check_start_script",
        "stop_studio",
        "start_studio",
        "wait_studio",
        "verify_studio_version",
    ]
    commands = [command for command, _ in device.commands]
    assert commands[0].startswith(f"test -f {REMOTE_START_SCRIPT}")
    assert all(
        command.startswith(f"NAME={name};")
        for command, name in zip(
            commands[1:5], ("xarmdaemon", "xarmcore", "xarmparam", "xarm_jedi"), strict=True
        )
    )
    assert commands[5] == (
        f"nohup sh {REMOTE_START_SCRIPT} >{REMOTE_START_LOG} 2>&1 </dev/null & echo $!"
    )
    assert all(sudo for _, sudo in device.commands[1:])
    assert not any("reboot" in command.lower() for command in commands)


def test_restart_service_refuses_to_stop_when_start_script_missing() -> None:
    device = RestartSession(start_script_present=False)
    reader = StudioReader([])

    result = _restart_service().restart(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
    )

    assert result.succeeded is False
    assert result.error_code is ErrorCode.STUDIO_START_SCRIPT_MISSING
    assert result.failure_step == "check_start_script"
    assert result.reason is not None
    assert result.version_before is None
    assert [step.name for step in result.steps] == ["check_start_script"]
    assert result.steps[0].succeeded is False
    assert reader.calls == 0
    assert len(device.commands) == 1
    assert not any(command.startswith("NAME=") for command, _ in device.commands)


def test_restart_service_reports_version_read_failure_before_stop() -> None:
    device = RestartSession()
    reader = StudioReader([DeviceReadError("studio websocket unavailable", stage="versions")])

    result = _restart_service().restart(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
    )

    assert result.succeeded is False
    assert result.error_code is ErrorCode.STUDIO_VERSION_READ_FAILED
    assert result.failure_step == "read_studio_version"
    assert result.version_before is None
    assert result.reason is not None and "studio websocket unavailable" in result.reason
    assert [step.name for step in result.steps] == [
        "check_start_script",
        "read_studio_version",
    ]
    assert not any(command.startswith("NAME=") for command, _ in device.commands)
    assert not any("nohup sh" in command for command, _ in device.commands)


def test_restart_service_unconfirmed_stop_does_not_start() -> None:
    device = RestartSession(stop_raises=True)
    reader = StudioReader([Version.parse("2.8.2")])

    result = _restart_service().restart(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
    )

    assert result.succeeded is False
    assert result.error_code is ErrorCode.STUDIO_STOP_NOT_CONFIRMED
    assert result.failure_step == "stop_studio"
    assert result.version_before == Version.parse("2.8.2")
    assert result.stop_message is not None
    assert result.stop_message.startswith("not confirmed:")
    assert [step.name for step in result.steps] == ["check_start_script", "stop_studio"]
    assert result.steps[1].succeeded is False
    assert result.steps[1].message is not None
    assert result.steps[1].message.startswith("not confirmed:")
    assert reader.calls == 1
    assert not any("nohup sh" in command for command, _ in device.commands)


def test_restart_service_start_failure_does_not_wait() -> None:
    device = RestartSession(start_result=RemoteCommandResult(3, stderr="start failed"))
    reader = StudioReader([Version.parse("2.8.2")])

    result = _restart_service().restart(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
    )

    assert result.succeeded is False
    assert result.error_code is ErrorCode.STUDIO_START_COMMAND_FAILED
    assert result.failure_step == "start_studio"
    assert result.start_pid is None
    assert result.reason is not None and "start failed" in result.reason
    assert [step.name for step in result.steps] == [
        "check_start_script",
        "stop_studio",
        "start_studio",
    ]
    assert result.steps[-1].succeeded is False
    assert result.steps[-1].exit_status == 3
    assert reader.calls == 1


def test_restart_service_timeout_reports_attempts_and_waited() -> None:
    device = RestartSession()
    clock = RestartClock()
    reader = StudioReader(
        [
            Version.parse("2.8.2"),
            DeviceReadError("still starting", stage="versions"),
            DeviceReadError("still starting", stage="versions"),
            DeviceReadError("still starting", stage="versions"),
        ]
    )

    result = _restart_service(clock).restart(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
    )

    assert result.succeeded is False
    assert result.error_code is ErrorCode.STUDIO_NOT_READY
    assert result.failure_step == "wait_studio"
    assert result.version_before == Version.parse("2.8.2")
    assert result.version_after is None
    assert result.read_attempts == 3
    assert result.waited_s == 1.0
    assert result.reason is not None and "still starting" in result.reason
    assert [step.name for step in result.steps][-1] == "wait_studio"
    assert result.steps[-1].succeeded is False
    assert result.steps[-1].message is not None
    assert "still starting" in result.steps[-1].message


def test_restart_service_version_change_fails_verification() -> None:
    device = RestartSession()
    reader = StudioReader([Version.parse("2.8.2"), Version.parse("2.8.1")])

    result = _restart_service().restart(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
    )

    assert result.succeeded is False
    assert result.error_code is ErrorCode.STUDIO_VERSION_CHANGED
    assert result.failure_step == "verify_studio_version"
    assert result.version_matched is False
    assert [step.name for step in result.steps][-1] == "verify_studio_version"
    assert result.steps[-1].succeeded is False
    assert result.steps[-1].message is not None
    assert "2.8.2" in result.steps[-1].message
    assert "2.8.1" in result.steps[-1].message


def test_restart_service_rejects_non_positive_timeouts() -> None:
    device = RestartSession()
    service = StudioService(restart_timeout_s=0.0)

    with pytest.raises(ConfigurationError):
        service.restart(
            device,  # type: ignore[arg-type]
            command_timeout_s=60.0,
            studio_version_reader=StudioReader([]),
        )

    assert device.commands == []


def test_restart_with_expected_version_verifies_target_without_pre_read() -> None:
    """安装后校验：跳过重启前读取，启动后的版本必须等于目标版本。"""
    device = RestartSession()
    reader = StudioReader([Version.parse("2.8.2")])

    result = _restart_service().restart(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
        expected_version=Version.parse("2.8.2"),
    )

    assert result.succeeded is True
    assert result.error_code is None
    assert result.version_before is None
    assert result.version_after == Version.parse("2.8.2")
    assert result.expected_version == Version.parse("2.8.2")
    assert result.version_matched is True
    assert reader.calls == 1
    assert [step.name for step in result.steps] == [
        "check_start_script",
        "stop_studio",
        "start_studio",
        "wait_studio",
        "verify_studio_version",
    ]


def test_restart_with_expected_version_reports_mismatch() -> None:
    device = RestartSession()
    reader = StudioReader([Version.parse("2.8.1")])

    result = _restart_service().restart(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
        expected_version=Version.parse("2.8.2"),
    )

    assert result.succeeded is False
    assert result.error_code is ErrorCode.STUDIO_UPDATE_VERIFICATION_FAILED
    assert result.failure_step == "verify_studio_version"
    assert result.version_before is None
    assert result.version_after == Version.parse("2.8.1")
    assert result.expected_version == Version.parse("2.8.2")
    assert result.version_matched is False
    assert result.reason is not None
    assert "2.8.1" in result.reason and "2.8.2" in result.reason
    assert result.steps[-1].succeeded is False
    assert result.steps[-1].error_code is None


def test_restart_with_expected_version_reports_timeout_as_not_ready() -> None:
    device = RestartSession()
    clock = RestartClock()
    reader = StudioReader(
        [
            DeviceReadError("still starting", stage="versions"),
            DeviceReadError("still starting", stage="versions"),
            DeviceReadError("still starting", stage="versions"),
        ]
    )

    result = _restart_service(clock).restart(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
        expected_version=Version.parse("2.8.2"),
    )

    assert result.succeeded is False
    assert result.error_code is ErrorCode.STUDIO_NOT_READY
    assert result.failure_step == "wait_studio"
    assert result.expected_version == Version.parse("2.8.2")
    assert result.version_after is None
    assert result.read_attempts == 3


def test_restart_default_timeout_covers_real_daemon_and_core_startup() -> None:
    """现场重启到 Studio 首次可读实测约 54s，默认等待必须留足余量。"""
    assert STUDIO_RESTART_TIMEOUT_S >= 90.0


def test_start_only_launches_without_stopping_and_verifies_readable_version() -> None:
    device = RestartSession()
    clock = RestartClock()
    reader = StudioReader(
        [
            DeviceReadError("studio not ready yet", stage="versions"),
            Version.parse("2.8.0"),
        ]
    )

    result = _restart_service(clock).start(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
    )

    assert result.succeeded is True
    assert result.version == Version.parse("2.8.0")
    assert result.start_pid == "4321"
    assert result.read_attempts == 2
    assert result.waited_s == 0.5
    assert result.failure_step is None
    assert result.error_code is None
    assert [step.name for step in result.steps] == [
        "check_start_script",
        "start_studio",
        "wait_studio",
        "verify_studio_started",
    ]
    commands = [command for command, _ in device.commands]
    assert not any(command.startswith("NAME=") for command in commands)
    assert commands[0].startswith(f"test -f {REMOTE_START_SCRIPT}")
    assert commands[1] == (
        f"nohup sh {REMOTE_START_SCRIPT} >{REMOTE_START_LOG} 2>&1 </dev/null & echo $!"
    )
    assert all(sudo for _, sudo in device.commands[1:])
    assert not any("reboot" in command.lower() for command in commands)


def test_start_only_refuses_to_start_when_start_script_missing() -> None:
    device = RestartSession(start_script_present=False)
    reader = StudioReader([])

    result = _restart_service().start(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
    )

    assert result.succeeded is False
    assert result.error_code is ErrorCode.STUDIO_START_SCRIPT_MISSING
    assert result.failure_step == "check_start_script"
    assert [step.name for step in result.steps] == ["check_start_script"]
    assert not any("nohup sh" in command for command, _ in device.commands)
    assert not any(command.startswith("NAME=") for command, _ in device.commands)
    assert reader.calls == 0


def test_start_only_start_command_failure_does_not_poll() -> None:
    device = RestartSession(start_result=RemoteCommandResult(3, stderr="start failed"))
    reader = StudioReader([])

    result = _restart_service().start(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
    )

    assert result.succeeded is False
    assert result.error_code is ErrorCode.STUDIO_START_COMMAND_FAILED
    assert result.failure_step == "start_studio"
    assert result.start_pid is None
    assert [step.name for step in result.steps] == ["check_start_script", "start_studio"]
    assert reader.calls == 0


def test_start_only_timeout_reports_not_ready_without_stopping() -> None:
    device = RestartSession()
    clock = RestartClock()
    reader = StudioReader(
        [
            DeviceReadError("still starting", stage="versions"),
            DeviceReadError("still starting", stage="versions"),
            DeviceReadError("still starting", stage="versions"),
        ]
    )

    result = _restart_service(clock).start(
        device,  # type: ignore[arg-type]
        command_timeout_s=60.0,
        studio_version_reader=reader,
    )

    assert result.succeeded is False
    assert result.error_code is ErrorCode.STUDIO_NOT_READY
    assert result.failure_step == "wait_studio"
    assert result.version is None
    assert result.read_attempts == 3
    assert result.waited_s == 1.0
    assert not any(command.startswith("NAME=") for command, _ in device.commands)
    assert [step.name for step in result.steps][-1] == "wait_studio"
