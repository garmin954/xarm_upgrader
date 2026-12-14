"""用户主动重启控制器：逐台校验、获取设备锁、重启并等待恢复。

与升级流程共用同一套设备校验（架构、身份、SN/机型/控制器、版本），但
**不解析升级包**：本命令不安装任何包，包校验不适用。校验通过后才获取
设备锁，并下发唯一一次 ``sudo reboot``；锁由 ``session.reboot()`` 在
重启前释放，避免重启后残留。

单台失败不阻止后续 IP；操作员取消会停止后续设备。取消只在安全边界
生效：重启命令下发前的检查由 ``RebootService`` 负责，等待恢复期间由
重连轮询负责。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.application.device_snapshot_reader import DeviceSnapshotReader
from xarm_upgrader.application.lock_release import lock_release_error, lock_release_warning
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.application.reboot_service import RebootService
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.exceptions import UpgradeAbort, UpgradeCancelled
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.progress import (
    DEFAULT_PROGRESS_REPORTER,
    ProgressEvent,
    ProgressReporter,
)


@dataclass(frozen=True, slots=True)
class DeviceRebootResult:
    """一台控制器的主动重启结果。"""

    ip: str
    attempted: bool = False
    ready: bool = False
    waited_s: float = 0.0
    error_code: ErrorCode | None = None
    message: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.attempted and self.ready and self.error_code is None


@dataclass(frozen=True, slots=True)
class RebootCommandResult:
    """一次主动重启发起的汇总。"""

    devices: tuple[DeviceRebootResult, ...]
    warnings: tuple[str, ...] = ()
    cancelled: bool = False

    @property
    def succeeded(self) -> bool:
        return not self.cancelled and all(device.succeeded for device in self.devices)

    @property
    def ready_devices(self) -> tuple[DeviceRebootResult, ...]:
        return tuple(device for device in self.devices if device.succeeded)


class RebootCommand:
    """逐台执行用户主动重启；单台失败不阻止后续设备。"""

    def __init__(
        self,
        factory: DeviceFactory,
        *,
        snapshot_reader: DeviceSnapshotReader | None = None,
        reboot: RebootService | None = None,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._factory = factory
        self._snapshot_reader = snapshot_reader or DeviceSnapshotReader(reporter=reporter)
        self._reboot = reboot or RebootService(reporter=reporter)
        self._reporter = reporter

    def run(
        self,
        ips: Sequence[str],
        config: AppConfig,
        *,
        cancellation: CancellationCheck | None = None,
    ) -> RebootCommandResult:
        """按输入顺序逐台重启；不做并发、不重试、不自动再来一次。"""
        token = cancellation or CancellationToken()
        devices: list[DeviceRebootResult] = []
        warnings: list[str] = []
        cancelled = False

        for ip in ips:
            if token.is_cancelled:
                cancelled = True
                break
            log = self._reporter.for_device(ip, "reboot")
            session: DeviceSession | None = None
            try:
                session = self._factory.open(ip, config=config)
                log.info("validating identity, architecture and versions before reboot")
                # 与升级写阶段使用同一套门禁：架构、身份、SN/机型/控制器、版本。
                # 不解析包：本命令不安装任何内容。
                self._snapshot_reader.read(session, config)
                # 先拿设备锁，避免与另一个遵守锁协议的工具并发操作同一台设备。
                session.acquire_upgrade_lock()
                outcome = self._reboot.reboot_once_and_wait(
                    session,
                    timeout_s=config.common.reboot_wait_s,
                    cancellation=token,
                )
                result = DeviceRebootResult(
                    ip=ip,
                    attempted=outcome.attempted,
                    ready=outcome.ready,
                    waited_s=outcome.waited_s,
                    message=None if outcome.ready else outcome.reason,
                )
                if result.succeeded:
                    log.info("controller is reachable again after %.1fs", outcome.waited_s)
                else:
                    log.warning(
                        "controller did not become ready: %s",
                        result.message or "no detail",
                    )
            except UpgradeCancelled as exc:
                cancelled = True
                result = DeviceRebootResult(
                    ip=ip,
                    error_code=exc.code,
                    message=(
                        "cancelled while preparing or waiting for the reboot; the command "
                        "may already have been sent — verify the controller state manually"
                    ),
                )
                log.warning("reboot cancelled: %s", exc)
                devices.append(result)
                break
            except UpgradeAbort as exc:
                result = DeviceRebootResult(
                    ip=ip,
                    error_code=exc.code,
                    message=str(exc),
                )
                log.warning("reboot aborted: [%s] %s", exc.code.value, exc)
            finally:
                if session is not None:
                    release_error = lock_release_error(session)
                    if release_error is not None:
                        warning = lock_release_warning(release_error)
                        log.emit(
                            ProgressEvent(
                                name="lock.release_failed",
                                level="warning",
                                stage="lock",
                                detail=warning,
                            )
                        )
                        warnings.append(f"{ip}: {warning}")
                    try:
                        session.close()
                    except UpgradeAbort as exc:
                        warnings.append(
                            f"{ip}: closing the session or releasing the lock failed: {exc}"
                        )
            devices.append(result)

        return RebootCommandResult(
            devices=tuple(devices),
            warnings=tuple(warnings),
            cancelled=cancelled,
        )


__all__ = ["DeviceRebootResult", "RebootCommand", "RebootCommandResult"]
