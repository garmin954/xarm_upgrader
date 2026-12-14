"""``UnlockCommand`` 的锁检查与受控删除测试。

不连接设备：会话、快照读取和日志全部使用替身。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.support import RecordingProgressReporter
from xarm_upgrader.application.unlock_command import UnlockCommand
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.exceptions import (
    DeviceBusyError,
    DeviceIdentityError,
    UpgradeCancelled,
)
from xarm_upgrader.domain.models.lock import LockEvaluation, LockRecord, LockState

IP = "192.168.1.10"


class FakeSession:
    def __init__(
        self,
        *,
        evaluation: LockEvaluation | None = None,
        remove_error: Exception | None = None,
        close_error: Exception | None = None,
    ) -> None:
        self.ip = IP
        self.evaluation = evaluation or LockEvaluation(state=LockState.ABSENT)
        self._remove_error = remove_error
        self._close_error = close_error
        self.closed = False
        self.removed: list[LockRecord] = []

    def inspect_upgrade_lock(self) -> LockEvaluation:
        return self.evaluation

    def remove_stale_upgrade_lock(self, expected: LockRecord) -> None:
        if self._remove_error is not None:
            raise self._remove_error
        self.removed.append(expected)

    def close(self) -> None:
        self.closed = True
        if self._close_error is not None:
            raise self._close_error


class FakeFactory:
    def __init__(self, session: FakeSession) -> None:
        self._session = session
        self.opened: list[str] = []

    def open(self, ip: str, *, config: Any) -> FakeSession:
        del config
        self.opened.append(ip)
        return self._session


class FakeSnapshotReader:
    def __init__(self, error: Exception | None = None) -> None:
        self._error = error
        self.reads: list[str] = []

    def read(self, session: FakeSession, config: Any) -> None:
        del config
        self.reads.append(session.ip)
        if self._error is not None:
            raise self._error


def _record(pid: int = 15336, task_id: str = "old-task") -> LockRecord:
    return LockRecord(
        pid=pid,
        started_at="2026-12-14T07:39:42+00:00",
        client_id="client",
        task_id=task_id,
    )


def _command(
    session: FakeSession,
    *,
    reader: FakeSnapshotReader | None = None,
    reporter: RecordingProgressReporter | None = None,
) -> tuple[UnlockCommand, FakeSnapshotReader, RecordingProgressReporter]:
    reader = reader or FakeSnapshotReader()
    reporter = reporter or RecordingProgressReporter()
    command = UnlockCommand(
        FakeFactory(session),  # type: ignore[arg-type]
        snapshot_reader=reader,  # type: ignore[arg-type]
        reporter=reporter,
    )
    return command, reader, reporter


def test_absent_lock_is_reported_without_writing(config_file: Path) -> None:
    session = FakeSession()
    command, reader, _ = _command(session)

    result = command.run((IP,), load_config(config_file))

    assert reader.reads == [IP]
    assert result.succeeded is True
    assert result.devices[0].lock_state is LockState.ABSENT
    assert result.devices[0].removed is False
    assert session.removed == []
    assert session.closed is True


def test_stale_lock_requires_confirmation_before_deletion(config_file: Path) -> None:
    record = _record()
    session = FakeSession(evaluation=LockEvaluation(state=LockState.STALE, record=record))
    command, _, reporter = _command(session)

    result = command.run((IP,), load_config(config_file))

    assert result.succeeded is False
    device = result.devices[0]
    assert device.lock_state is LockState.STALE
    assert device.requires_confirmation is True
    assert device.removed is False
    assert "input" not in (device.message or "")  # CLI 的交互提示不在应用层文本里
    assert "not confirmed" in (device.message or "")
    assert session.removed == []
    assert any("not confirmed" in message for message in reporter.messages(level="warning"))


def test_stale_lock_is_removed_with_confirmation(config_file: Path) -> None:
    record = _record()
    session = FakeSession(evaluation=LockEvaluation(state=LockState.STALE, record=record))
    command, _, _ = _command(session)

    result = command.run((IP,), load_config(config_file), confirm=lambda _record: True)

    assert result.succeeded is True
    assert result.devices[0].removed is True
    assert result.devices[0].record == record
    assert session.removed == [record]
    assert "removed stale device lock" in (result.devices[0].message or "")


def test_confirmation_callback_can_decline_removal(config_file: Path) -> None:
    record = _record()
    session = FakeSession(evaluation=LockEvaluation(state=LockState.STALE, record=record))
    command, _, _ = _command(session)

    result = command.run((IP,), load_config(config_file), confirm=lambda _record: False)

    assert result.succeeded is False
    assert result.devices[0].requires_confirmation is True
    assert session.removed == []


def test_held_lock_is_never_removed_even_with_confirmation(config_file: Path) -> None:
    record = _record()
    session = FakeSession(
        evaluation=LockEvaluation(state=LockState.HELD, record=record, detail="held by pid 1")
    )
    command, _, _ = _command(session)

    result = command.run((IP,), load_config(config_file), confirm=lambda _record: True)

    assert result.succeeded is False
    device = result.devices[0]
    assert device.lock_state is LockState.HELD
    assert device.error_code is ErrorCode.DEVICE_BUSY
    assert "refusing to remove" in (device.message or "")
    assert session.removed == []


def test_foreign_and_unreadable_locks_are_never_removed(config_file: Path) -> None:
    for evaluation in (
        LockEvaluation(state=LockState.FOREIGN, record=_record(), detail="other client"),
        LockEvaluation(state=LockState.UNREADABLE, detail="bad json"),
    ):
        session = FakeSession(evaluation=evaluation)
        command, _, _ = _command(session)
        result = command.run((IP,), load_config(config_file), confirm=lambda _record: True)
        assert result.succeeded is False
        assert result.devices[0].error_code is ErrorCode.DEVICE_BUSY
        assert session.removed == []


def test_validation_failure_blocks_lock_inspection(config_file: Path) -> None:
    session = FakeSession(evaluation=LockEvaluation(state=LockState.STALE, record=_record()))
    reader = FakeSnapshotReader(error=DeviceIdentityError("bad sn", stage="identity"))
    command, _, _ = _command(session, reader=reader)

    result = command.run((IP,), load_config(config_file), confirm=lambda _record: True)

    assert result.succeeded is False
    assert result.devices[0].error_code is ErrorCode.DEVICE_IDENTITY_INVALID
    assert session.removed == []
    assert session.closed is True


def test_remove_failure_is_reported_per_device(config_file: Path) -> None:
    session = FakeSession(
        evaluation=LockEvaluation(state=LockState.STALE, record=_record()),
        remove_error=DeviceBusyError("lock changed", stage="lock"),
    )
    command, _, _ = _command(session)

    result = command.run((IP,), load_config(config_file), confirm=lambda _record: True)

    assert result.succeeded is False
    assert result.devices[0].error_code is ErrorCode.DEVICE_BUSY
    assert "lock changed" in (result.devices[0].message or "")


def test_close_failure_becomes_a_warning(config_file: Path) -> None:
    session = FakeSession(close_error=DeviceBusyError("close failed", stage="session"))
    command, _, _ = _command(session)

    result = command.run((IP,), load_config(config_file))

    assert result.succeeded is True
    assert any("close failed" in warning for warning in result.warnings)


def test_cancellation_stops_later_devices(config_file: Path) -> None:
    from xarm_upgrader.application.cancellation_service import CancellationToken

    token = CancellationToken()
    token.cancel("operator pressed Ctrl+C")
    session = FakeSession()
    command, reader, _ = _command(session)

    result = command.run((IP,), load_config(config_file), cancellation=token)

    assert result.cancelled is True
    assert result.succeeded is False
    assert reader.reads == []


def test_upgrade_abort_during_cancel_is_stopped(config_file: Path) -> None:
    from xarm_upgrader.application.cancellation_service import CancellationToken

    class CancellingReader(FakeSnapshotReader):
        def read(self, session: FakeSession, config: Any) -> None:
            del session, config
            raise UpgradeCancelled("operator pressed Ctrl+C", stage="unlock")

    session = FakeSession()
    command = UnlockCommand(
        FakeFactory(session),  # type: ignore[arg-type]
        snapshot_reader=CancellingReader(),  # type: ignore[arg-type]
        reporter=RecordingProgressReporter(),
    )
    token = CancellationToken()

    result = command.run((IP,), load_config(config_file), cancellation=token)

    assert result.cancelled is True
    assert result.devices[0].error_code is ErrorCode.UPGRADE_CANCELLED
    assert session.closed is True
