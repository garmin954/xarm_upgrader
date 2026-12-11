"""``BatchManager`` 的串行与失败隔离测试。

使用替身工厂与替身编排器：不打开任何会话。验证的是批次语义，不是设备
流程（见 ``test_upgrade_orchestrator.py``）。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from tests.support import RecordingProgressReporter
from xarm_upgrader.application.batch_manager import BatchManager, _log_device_result
from xarm_upgrader.application.cancellation_service import (
    CTRL_C_REASON,
    CancellationToken,
)
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import (
    ConnectionError as DeviceConnectionError,
)
from xarm_upgrader.domain.exceptions import (
    DeviceBusyError,
    UpgradeCancelled,
)
from xarm_upgrader.domain.models.results import DeviceUpgradeResult, ModuleResult
from xarm_upgrader.infrastructure.logging import LoggingProgressReporter


class FakeSession:
    def __init__(self, ip: str, *, close_error: Exception | None = None) -> None:
        self.ip = ip
        self.closed = False
        self._close_error = close_error

    def close(self) -> None:
        self.closed = True
        if self._close_error is not None:
            raise self._close_error


class FakeFactory:
    def __init__(self, *, close_errors: dict[str, Exception] | None = None) -> None:
        self.opened: list[str] = []
        self.sessions: list[FakeSession] = []
        self._close_errors = close_errors or {}

    def open(self, ip: str, *, config: Any) -> FakeSession:
        del config
        self.opened.append(ip)
        session = FakeSession(ip, close_error=self._close_errors.get(ip))
        self.sessions.append(session)
        return session


class FakeOrchestrator:
    """按 IP 返回预置结果；``errors`` 里的 IP 直接抛异常。"""

    def __init__(
        self,
        *,
        states: dict[str, DeviceState] | None = None,
        errors: dict[str, Exception] | None = None,
    ) -> None:
        self._states = states or {}
        self._errors = errors or {}
        self.calls: list[str] = []

    def upgrade_device(self, session: FakeSession, request: Any, *, cancellation: Any):
        del request, cancellation
        self.calls.append(session.ip)
        error = self._errors.get(session.ip)
        if error is not None:
            raise error
        return DeviceUpgradeResult(ip=session.ip, state=self._states[session.ip])


def _request(config_file: Path, ips: tuple[str, ...]) -> BatchRequest:
    return BatchRequest(ips=ips, config=load_config(config_file))


# ---------------------------------------------------------------------------
# 串行
# ---------------------------------------------------------------------------


def test_devices_are_processed_in_input_order(config_file: Path) -> None:
    factory = FakeFactory()
    orchestrator = FakeOrchestrator(
        states={
            "192.168.1.10": DeviceState.SUCCESS,
            "192.168.1.11": DeviceState.SUCCESS,
        }
    )
    manager = BatchManager(factory, orchestrator)  # type: ignore[arg-type]

    result = manager.run(_request(config_file, ("192.168.1.10", "192.168.1.11")))

    assert factory.opened == ["192.168.1.10", "192.168.1.11"]
    assert orchestrator.calls == ["192.168.1.10", "192.168.1.11"]
    assert [device.ip for device in result.devices] == ["192.168.1.10", "192.168.1.11"]
    assert all(session.closed for session in factory.sessions)
    assert result.cancelled is False


def test_each_device_gets_a_fresh_session(config_file: Path) -> None:
    factory = FakeFactory()
    orchestrator = FakeOrchestrator(
        states={"192.168.1.10": DeviceState.SUCCESS, "192.168.1.11": DeviceState.SUCCESS}
    )
    manager = BatchManager(factory, orchestrator)  # type: ignore[arg-type]

    manager.run(_request(config_file, ("192.168.1.10", "192.168.1.11")))

    assert len(factory.sessions) == 2
    assert factory.sessions[0] is not factory.sessions[1]


# ---------------------------------------------------------------------------
# 失败隔离
# ---------------------------------------------------------------------------


def test_device_failure_does_not_stop_the_next_device(config_file: Path) -> None:
    factory = FakeFactory()
    orchestrator = FakeOrchestrator(
        states={"192.168.1.11": DeviceState.SUCCESS},
        errors={
            "192.168.1.10": DeviceConnectionError("unreachable", stage="session"),
        },
    )
    manager = BatchManager(factory, orchestrator)  # type: ignore[arg-type]

    result = manager.run(_request(config_file, ("192.168.1.10", "192.168.1.11")))

    assert factory.opened == ["192.168.1.10", "192.168.1.11"]
    assert result.devices[0].state is DeviceState.FAILED
    assert result.devices[1].state is DeviceState.SUCCESS
    assert result.succeeded is False
    assert all(session.closed for session in factory.sessions)


def test_blocking_error_marks_the_device_blocked(config_file: Path) -> None:
    orchestrator = FakeOrchestrator(
        errors={"192.168.1.10": DeviceBusyError("lock held", stage="lock")}
    )
    manager = BatchManager(FakeFactory(), orchestrator)  # type: ignore[arg-type]

    result = manager.run(_request(config_file, ("192.168.1.10",)))

    assert result.devices[0].state is DeviceState.BLOCKED
    assert result.devices[0].error_code is ErrorCode.DEVICE_BUSY


def test_close_failure_becomes_a_warning_not_a_device_failure(config_file: Path) -> None:
    factory = FakeFactory(
        close_errors={"192.168.1.10": DeviceBusyError("release failed", stage="lock")}
    )
    orchestrator = FakeOrchestrator(states={"192.168.1.10": DeviceState.SUCCESS})
    manager = BatchManager(factory, orchestrator)  # type: ignore[arg-type]

    result = manager.run(_request(config_file, ("192.168.1.10",)))

    assert result.devices[0].state is DeviceState.SUCCESS
    assert any("release failed" in warning for warning in result.warnings)


# ---------------------------------------------------------------------------
# 取消
# ---------------------------------------------------------------------------


def test_cancelled_result_stops_later_ips(config_file: Path) -> None:
    factory = FakeFactory()
    orchestrator = FakeOrchestrator(
        states={"192.168.1.10": DeviceState.STOPPED, "192.168.1.11": DeviceState.SUCCESS}
    )
    manager = BatchManager(factory, orchestrator)  # type: ignore[arg-type]

    result = manager.run(_request(config_file, ("192.168.1.10", "192.168.1.11")))

    assert factory.opened == ["192.168.1.10"]
    assert result.cancelled is True
    assert result.succeeded is False


def test_cancelled_token_before_the_first_device_starts_nothing(config_file: Path) -> None:
    token = CancellationToken()
    token.cancel("operator pressed Ctrl+C")
    factory = FakeFactory()
    manager = BatchManager(factory, FakeOrchestrator())  # type: ignore[arg-type]

    result = manager.run(_request(config_file, ("192.168.1.10",)), cancellation=token)

    assert factory.opened == []
    assert result.devices == ()
    assert result.cancelled is True
    assert result.succeeded is False, "取消的批次不能返回成功"


def test_cancelled_batch_logs_the_ctrl_c_termination(config_file: Path) -> None:
    """批次结束时写一条明确的 Ctrl+C 主动终止记录。"""
    reporter = RecordingProgressReporter()
    token = CancellationToken()
    token.cancel(CTRL_C_REASON)
    manager = BatchManager(FakeFactory(), FakeOrchestrator(), reporter=reporter)  # type: ignore[arg-type]

    result = manager.run(
        _request(config_file, ("192.168.1.10", "192.168.1.11")),
        cancellation=token,
    )

    assert result.cancelled is True
    event = next(event for event in reporter.events if event.name == "batch.cancelled")
    assert event.level == "warning"
    assert "Ctrl+C" in (event.detail or "")
    assert dict(event.fields) == {"processed": "0", "not_started": "2"}


def test_orchestrator_cancellation_exception_stops_the_batch(config_file: Path) -> None:
    factory = FakeFactory()
    orchestrator = FakeOrchestrator(
        errors={"192.168.1.10": UpgradeCancelled("operator pressed Ctrl+C", stage="safe")}
    )
    manager = BatchManager(factory, orchestrator)  # type: ignore[arg-type]

    result = manager.run(_request(config_file, ("192.168.1.10", "192.168.1.11")))

    assert factory.opened == ["192.168.1.10"]
    assert result.devices[0].state is DeviceState.STOPPED
    assert result.cancelled is True


def test_failed_device_emits_exactly_one_error(config_file: Path) -> None:
    """设备级最终结果是默认级别下唯一的 ERROR。"""
    reporter = RecordingProgressReporter()
    manager = BatchManager(
        FakeFactory(),  # type: ignore[arg-type]
        FakeOrchestrator(states={"192.168.1.10": DeviceState.FAILED}),  # type: ignore[arg-type]
        reporter=reporter,
    )

    manager.run(_request(config_file, ("192.168.1.10",)))

    errors = [record for record in reporter.records if record.level == "error"]
    assert len(errors) == 1
    assert "FAILED" in errors[0].message
    finished = next(event for event in reporter.events if event.name == "device.finish")
    assert finished.state == "FAILED"
    assert (finished.index, finished.total) == (1, 1)


def test_failed_device_logs_only_one_error_with_module_context(caplog) -> None:
    """设备级最终结果只打一条 ERROR，并带失败模块名和错误码。"""
    result = DeviceUpgradeResult(
        ip="192.168.1.10",
        state=DeviceState.FAILED,
        modules=(
            ModuleResult(item=UpgradeItemType.SERVO, state=ModuleState.FAILED),
            ModuleResult(item=UpgradeItemType.END_IO, state=ModuleState.PENDING),
        ),
        error_code=ErrorCode.DEVICE_NOT_DISABLED,
        message="joint motors are enabled on axes [1, 2, 3]",
    )

    with caplog.at_level(logging.ERROR, logger="xarm_upgrader"):
        _log_device_result(LoggingProgressReporter().for_device("192.168.1.10"), 1, 1, result)

    errors = [
        record
        for record in caplog.records
        if record.name == "xarm_upgrader" and record.levelno == logging.ERROR
    ]
    assert len(errors) == 1
    text = errors[0].getMessage()
    assert "DEVICE_NOT_DISABLED" in text
    assert "servo:" in text
    assert "joint motors are enabled" in text


# ---------------------------------------------------------------------------
# 空批次
# ---------------------------------------------------------------------------


def test_empty_target_list_returns_an_empty_successful_batch(config_file: Path) -> None:
    manager = BatchManager(FakeFactory(), FakeOrchestrator())  # type: ignore[arg-type]

    result = manager.run(_request(config_file, ()))

    assert result.devices == ()
    assert result.cancelled is False
    assert result.succeeded is True
