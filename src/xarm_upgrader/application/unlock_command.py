"""设备锁解锁命令：检查锁状态，仅经显式确认删除本机残留的 ``STALE`` 锁。

每台设备先完成与重启命令相同的架构、身份和版本校验；``HELD``、``FOREIGN``、
``UNREADABLE`` 一律拒绝删除。删除前重新读取并比对记录内容，避免误删检查后
被其他进程写入的新锁。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.application.device_snapshot_reader import DeviceSnapshotReader
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.exceptions import UpgradeAbort, UpgradeCancelled
from xarm_upgrader.domain.models.lock import LockRecord, LockState
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.progress import DEFAULT_PROGRESS_REPORTER, ProgressLogger, ProgressReporter

#: 删除 STALE 锁前的人工确认回调；返回 ``True`` 才允许删除。
LockRemovalConfirmation = Callable[[LockRecord], bool]


@dataclass(frozen=True, slots=True)
class DeviceUnlockResult:
    """一台控制器的锁检查/删除结果。"""

    ip: str
    lock_state: LockState | None = None
    record: LockRecord | None = None
    removed: bool = False
    requires_confirmation: bool = False
    error_code: ErrorCode | None = None
    message: str | None = None

    @property
    def succeeded(self) -> bool:
        if self.error_code is not None:
            return False
        if self.lock_state is LockState.ABSENT:
            return True
        return self.removed


@dataclass(frozen=True, slots=True)
class UnlockCommandResult:
    """一次解锁命令的汇总。"""

    devices: tuple[DeviceUnlockResult, ...]
    warnings: tuple[str, ...] = ()
    cancelled: bool = False

    @property
    def succeeded(self) -> bool:
        return not self.cancelled and all(device.succeeded for device in self.devices)


class UnlockCommand:
    """逐台检查并可选删除残留设备锁；单台失败不阻止后续设备。"""

    def __init__(
        self,
        factory: DeviceFactory,
        *,
        snapshot_reader: DeviceSnapshotReader | None = None,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._factory = factory
        self._snapshot_reader = snapshot_reader or DeviceSnapshotReader(reporter=reporter)
        self._reporter = reporter

    def run(
        self,
        ips: Sequence[str],
        config: AppConfig,
        *,
        confirm: LockRemovalConfirmation | None = None,
        cancellation: CancellationCheck | None = None,
    ) -> UnlockCommandResult:
        """按输入顺序逐台检查；没有 ``confirm`` 回调时不会删除任何锁。"""
        token = cancellation or CancellationToken()
        devices: list[DeviceUnlockResult] = []
        warnings: list[str] = []
        cancelled = False

        for ip in ips:
            if token.is_cancelled:
                cancelled = True
                break
            log = self._reporter.for_device(ip, "unlock")
            session: DeviceSession | None = None
            try:
                session = self._factory.open(ip, config=config)
                log.info("validating identity, architecture and versions before lock inspection")
                self._snapshot_reader.read(session, config)
                result = self._process(session, ip, confirm=confirm, log=log)
            except UpgradeCancelled as exc:
                cancelled = True
                result = DeviceUnlockResult(
                    ip=ip,
                    error_code=exc.code,
                    message=str(exc),
                )
                log.warning("unlock cancelled: %s", exc)
            except UpgradeAbort as exc:
                result = DeviceUnlockResult(
                    ip=ip,
                    error_code=exc.code,
                    message=str(exc),
                )
                log.warning("unlock aborted: [%s] %s", exc.code.value, exc)
            finally:
                if session is not None:
                    try:
                        session.close()
                    except UpgradeAbort as exc:
                        warnings.append(f"{ip}: closing the session failed: {exc}")
            devices.append(result)
            if cancelled:
                break

        return UnlockCommandResult(
            devices=tuple(devices),
            warnings=tuple(warnings),
            cancelled=cancelled,
        )

    def _process(
        self,
        session: DeviceSession,
        ip: str,
        *,
        confirm: LockRemovalConfirmation | None,
        log: ProgressLogger,
    ) -> DeviceUnlockResult:
        """检查一台设备的锁，并按确认状态决定是否删除。"""
        evaluation = session.inspect_upgrade_lock()
        record = evaluation.record
        if evaluation.state is LockState.ABSENT:
            log.info("device lock is absent; nothing to remove")
            return DeviceUnlockResult(
                ip=ip,
                lock_state=LockState.ABSENT,
                message="no device lock is present",
            )
        if evaluation.state is LockState.STALE:
            if record is None:
                return DeviceUnlockResult(
                    ip=ip,
                    lock_state=LockState.STALE,
                    error_code=ErrorCode.DEVICE_BUSY,
                    message="stale lock recorded without a record; refusing to remove",
                )
            confirmed = confirm(record) if confirm is not None else False
            if not confirmed:
                message = (
                    f"stale device lock found (pid={record.pid}, task={record.task_id}, "
                    f"client={record.client_id}, started_at={record.started_at}); "
                    "removal was not confirmed; run --unlock in an interactive terminal "
                    "and type 'remove' to delete it"
                )
                log.warning(
                    "stale device lock left in place: removal not confirmed (pid=%s, task=%s)",
                    record.pid,
                    record.task_id,
                )
                return DeviceUnlockResult(
                    ip=ip,
                    lock_state=LockState.STALE,
                    record=record,
                    requires_confirmation=True,
                    message=message,
                )
            session.remove_stale_upgrade_lock(record)
            log.info(
                "removed stale device lock (pid=%s, task=%s)",
                record.pid,
                record.task_id,
            )
            return DeviceUnlockResult(
                ip=ip,
                lock_state=LockState.STALE,
                record=record,
                removed=True,
                message=(
                    f"removed stale device lock (pid={record.pid}, task={record.task_id}, "
                    f"client={record.client_id}, started_at={record.started_at})"
                ),
            )
        message = (
            f"refusing to remove device lock ({evaluation.state.value}): "
            f"{evaluation.detail or 'no detail'}"
        )
        log.warning("lock not removable: %s", message)
        return DeviceUnlockResult(
            ip=ip,
            lock_state=evaluation.state,
            record=record,
            error_code=ErrorCode.DEVICE_BUSY,
            message=message,
        )


__all__ = [
    "DeviceUnlockResult",
    "LockRemovalConfirmation",
    "UnlockCommand",
    "UnlockCommandResult",
]
