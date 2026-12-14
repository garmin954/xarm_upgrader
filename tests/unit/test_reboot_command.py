"""``RebootCommand`` 的逐台重启、门禁与失败隔离测试。

不连接设备：会话、快照读取和重启服务全部替换成记录型替身。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.application.reboot_command import RebootCommand
from xarm_upgrader.application.reboot_service import RebootOutcome
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.exceptions import (
    DeviceBusyError,
    DeviceIdentityError,
    UpgradeCancelled,
)


class FakeSession:
    def __init__(
        self,
        ip: str,
        *,
        lock_error: Exception | None = None,
        close_error: Exception | None = None,
        lock_release_error: BaseException | None = None,
    ) -> None:
        self.ip = ip
        self.closed = False
        self.lock_acquired = False
        self._lock_error = lock_error
        self._close_error = close_error
        self.lock_release_error = lock_release_error

    def acquire_upgrade_lock(self) -> None:
        if self._lock_error is not None:
            raise self._lock_error
        self.lock_acquired = True

    def close(self) -> None:
        self.closed = True
        if self._close_error is not None:
            raise self._close_error


class FakeFactory:
    def __init__(self, sessions: dict[str, FakeSession]) -> None:
        self._sessions = sessions
        self.opened: list[str] = []

    def open(self, ip: str, *, config: Any) -> FakeSession:
        del config
        self.opened.append(ip)
        return self._sessions[ip]


class FakeSnapshotReader:
    def __init__(self, errors: dict[str, Exception] | None = None) -> None:
        self.read_ips: list[str] = []
        self._errors = errors or {}

    def read(self, session: FakeSession, config: Any) -> None:
        del config
        self.read_ips.append(session.ip)
        error = self._errors.get(session.ip)
        if error is not None:
            raise error


class FakeRebootService:
    def __init__(
        self,
        *,
        outcomes: dict[str, RebootOutcome] | None = None,
        errors: dict[str, Exception] | None = None,
    ) -> None:
        self.calls: list[str] = []
        self._outcomes = outcomes or {}
        self._errors = errors or {}

    def reboot_once_and_wait(
        self,
        session: FakeSession,
        *,
        timeout_s: float,
        cancellation: Any = None,
    ) -> RebootOutcome:
        del timeout_s, cancellation
        self.calls.append(session.ip)
        error = self._errors.get(session.ip)
        if error is not None:
            raise error
        return self._outcomes.get(
            session.ip,
            RebootOutcome(attempted=True, ready=True, waited_s=1.0),
        )


def _command(
    sessions: dict[str, FakeSession],
    *,
    reader: FakeSnapshotReader | None = None,
    reboot: FakeRebootService | None = None,
    reporter: Any = None,
) -> tuple[RebootCommand, FakeFactory, FakeSnapshotReader, FakeRebootService]:
    factory = FakeFactory(sessions)
    snapshot_reader = reader or FakeSnapshotReader()
    reboot_service = reboot or FakeRebootService()
    command = RebootCommand(
        factory,  # type: ignore[arg-type]
        snapshot_reader=snapshot_reader,  # type: ignore[arg-type]
        reboot=reboot_service,  # type: ignore[arg-type]
        **({"reporter": reporter} if reporter is not None else {}),
    )
    return command, factory, snapshot_reader, reboot_service


def test_each_device_is_validated_locked_rebooted_and_closed(config_file: Path) -> None:
    sessions = {
        "192.168.1.10": FakeSession("192.168.1.10"),
        "192.168.1.11": FakeSession("192.168.1.11"),
    }
    command, factory, reader, reboot = _command(sessions)

    result = command.run(("192.168.1.10", "192.168.1.11"), load_config(config_file))

    assert factory.opened == ["192.168.1.10", "192.168.1.11"]
    assert reader.read_ips == ["192.168.1.10", "192.168.1.11"]
    assert reboot.calls == ["192.168.1.10", "192.168.1.11"]
    assert all(session.lock_acquired for session in sessions.values())
    assert all(session.closed for session in sessions.values())
    assert result.succeeded is True
    assert [device.ready for device in result.devices] == [True, True]


def test_validation_failure_skips_reboot_and_continues(config_file: Path) -> None:
    sessions = {
        "192.168.1.10": FakeSession("192.168.1.10"),
        "192.168.1.11": FakeSession("192.168.1.11"),
    }
    reader = FakeSnapshotReader(
        errors={"192.168.1.10": DeviceIdentityError("bad identity", stage="identity")}
    )
    reboot = FakeRebootService()
    command, factory, _, _ = _command(sessions, reader=reader, reboot=reboot)

    result = command.run(("192.168.1.10", "192.168.1.11"), load_config(config_file))

    assert factory.opened == ["192.168.1.10", "192.168.1.11"]
    assert reboot.calls == ["192.168.1.11"], "校验失败后不得重启该设备"
    assert sessions["192.168.1.10"].lock_acquired is False
    assert sessions["192.168.1.10"].closed is True
    assert result.succeeded is False
    assert result.devices[0].error_code is ErrorCode.DEVICE_IDENTITY_INVALID
    assert result.devices[1].succeeded is True


def test_lock_failure_skips_reboot(config_file: Path) -> None:
    session = FakeSession(
        "192.168.1.10",
        lock_error=DeviceBusyError("lock held", stage="lock"),
    )
    reboot = FakeRebootService()
    command, _, _, _ = _command({"192.168.1.10": session}, reboot=reboot)

    result = command.run(("192.168.1.10",), load_config(config_file))

    assert reboot.calls == []
    assert result.succeeded is False
    assert result.devices[0].error_code is ErrorCode.DEVICE_BUSY
    assert session.closed is True


def test_not_ready_outcome_is_a_failure(config_file: Path) -> None:
    session = FakeSession("192.168.1.10")
    reboot = FakeRebootService(
        outcomes={
            "192.168.1.10": RebootOutcome(
                attempted=True,
                ready=False,
                waited_s=30.0,
                reason="device did not become reachable",
            )
        }
    )
    command, _, _, _ = _command({"192.168.1.10": session}, reboot=reboot)

    result = command.run(("192.168.1.10",), load_config(config_file))

    assert result.succeeded is False
    assert result.devices[0].succeeded is False
    assert result.devices[0].waited_s == 30.0
    assert "did not become reachable" in (result.devices[0].message or "")


def test_cancelled_before_first_device_opens_nothing(config_file: Path) -> None:
    token = CancellationToken()
    token.cancel("operator pressed Ctrl+C")
    command, factory, reader, reboot = _command({})

    result = command.run(
        ("192.168.1.10",),
        load_config(config_file),
        cancellation=token,
    )

    assert factory.opened == []
    assert reader.read_ips == []
    assert reboot.calls == []
    assert result.cancelled is True
    assert result.succeeded is False


def test_cancel_during_reboot_stops_later_devices(config_file: Path) -> None:
    sessions = {
        "192.168.1.10": FakeSession("192.168.1.10"),
        "192.168.1.11": FakeSession("192.168.1.11"),
    }
    reboot = FakeRebootService(
        errors={
            "192.168.1.10": UpgradeCancelled(
                "operator pressed Ctrl+C",
                stage="reconnect",
            )
        }
    )
    command, factory, _, _ = _command(sessions, reboot=reboot)

    result = command.run(("192.168.1.10", "192.168.1.11"), load_config(config_file))

    assert factory.opened == ["192.168.1.10"], "取消后不得启动下一台"
    assert result.cancelled is True
    assert result.devices[0].error_code is ErrorCode.UPGRADE_CANCELLED
    assert "verify the controller state manually" in (result.devices[0].message or "")
    assert sessions["192.168.1.10"].closed is True


def test_close_failure_becomes_a_warning(config_file: Path) -> None:
    session = FakeSession(
        "192.168.1.10",
        close_error=DeviceBusyError("release failed", stage="lock"),
    )
    command, _, _, _ = _command({"192.168.1.10": session})

    result = command.run(("192.168.1.10",), load_config(config_file))

    assert result.succeeded is True
    assert any("release failed" in warning for warning in result.warnings)


def test_lock_release_failure_is_reported_as_warning(config_file: Path) -> None:
    """重启前放锁失败必须进入结果警告与日志，不能被静默忽略。"""
    from tests.support import RecordingProgressReporter

    reporter = RecordingProgressReporter()
    session = FakeSession(
        "192.168.1.10",
        lock_release_error=DeviceBusyError("rm failed", stage="lock"),
    )
    command, _, _, _ = _command({"192.168.1.10": session}, reporter=reporter)

    result = command.run(("192.168.1.10",), load_config(config_file))

    assert result.succeeded is True
    assert any(
        "releasing the device lock before reboot failed" in warning for warning in result.warnings
    )
    assert any(
        record.level == "warning" and "lock" in record.message for record in reporter.records
    )
    assert any(
        event.name == "lock.release_failed" and event.level == "warning"
        for event in reporter.events
    )
