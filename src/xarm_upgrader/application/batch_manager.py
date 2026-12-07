"""Serial batch boundary."""

from __future__ import annotations

from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.result_service import ResultService, utcnow
from xarm_upgrader.application.upgrade_orchestrator import UpgradeOrchestrator
from xarm_upgrader.devices.device_factory import DeviceFactory
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.states import DeviceState
from xarm_upgrader.domain.exceptions import UpgradeCancelled, UpgradeError
from xarm_upgrader.domain.models.results import BatchResult, DeviceUpgradeResult
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.infrastructure.logging import DeviceLoggerAdapter, progress_logger


class BatchManager:
    """Process IPs one at a time; never start a second device concurrently.

    Failure isolation contract (confirmed 2026-12-02): a failure on one device
    stops only that device. Its session is closed and the next IP is processed
    with a fresh session and a fresh identity/version read. An aggregate
    non-zero exit code does not change this execution rule. Operator
    cancellation is the only case that prevents later IPs from starting.

    会话生命周期归本层：每台设备 ``factory.open()`` 一个新会话，处理完
    （无论成功、失败、取消）都在 ``finally`` 里 ``close()``。关闭时释放
    设备锁失败不掩盖设备结果，只记入批次警告。
    """

    def __init__(
        self,
        factory: DeviceFactory,
        orchestrator: UpgradeOrchestrator,
        results: ResultService | None = None,
    ) -> None:
        self._factory = factory
        self._orchestrator = orchestrator
        self._results = results or ResultService()

    def run(
        self,
        request: BatchRequest,
        *,
        cancellation: CancellationCheck | None = None,
    ) -> BatchResult:
        """按输入顺序逐台执行；单台失败继续下一台，取消则停止。

        ``cancellation`` 缺省时使用一个永不会取消的令牌。CLI 会安装
        SIGINT 处理器并传入同一个令牌（Phase 5 的取消接线）。
        """
        started = utcnow()
        token = cancellation or CancellationToken()
        devices: list[DeviceUpgradeResult] = []
        warnings: list[str] = []
        cancelled = False

        total = len(request.ips)
        progress_logger("-").info(
            "batch start: %d device(s), config=%s",
            total,
            request.config.config_path,
        )

        for index, ip in enumerate(request.ips, start=1):
            device_log = progress_logger(ip)
            if token.is_cancelled:
                cancelled = True
                device_log.warning(
                    "device %d/%d: not started because cancellation was requested",
                    index,
                    total,
                )
                break
            session = None
            device_log.info("device %d/%d: connecting and building the plan", index, total)
            try:
                session = self._factory.open(ip, config=request.config)
                result = self._orchestrator.upgrade_device(session, request, cancellation=token)
            except UpgradeCancelled as exc:
                result = self._results.stopped_device(ip, exc, started_at=started)
                cancelled = True
            except UpgradeError as exc:
                result = self._results.device_for_error(ip, exc, started_at=started)
            finally:
                if session is not None:
                    close_error = _close_quietly(session)
                    if close_error is not None:
                        warnings.append(
                            f"{ip}: closing the session or releasing the device lock "
                            f"failed: {close_error}"
                        )
                        device_log.warning("session close or lock release failed: %s", close_error)

            devices.append(result)
            _log_device_result(device_log, index, total, result)
            if result.state is DeviceState.STOPPED:
                # 取消是唯一会阻止后续 IP 启动的情况。
                cancelled = True
                break

        if token.is_cancelled:
            cancelled = True
        finished = utcnow()
        batch = self._results.batch(
            tuple(devices),
            started_at=started,
            finished_at=finished,
            warnings=tuple(warnings),
            cancelled=cancelled,
        )
        progress_logger("-").info(
            "batch finished: %d/%d device(s) succeeded, cancelled=%s, duration=%.1fs",
            len(batch.successful_devices),
            len(devices),
            batch.cancelled,
            batch.duration_s or 0.0,
        )
        return batch


def _log_device_result(
    device_log: DeviceLoggerAdapter,
    index: int,
    total: int,
    result: DeviceUpgradeResult,
) -> None:
    """输出设备级最终状态；失败时带错误码与原因。"""
    duration = result.duration_s
    duration_text = "-" if duration is None else f"{duration:.1f}s"
    if result.state is DeviceState.STOPPED:
        # 操作员取消不是设备故障；用 WARNING，避免控制台误读为失败。
        device_log.warning(
            "device %d/%d: %s (%s): %s",
            index,
            total,
            result.state.value,
            duration_text,
            result.message or "cancellation requested",
        )
        return
    if result.succeeded:
        device_log.info(
            "device %d/%d: %s (%s)",
            index,
            total,
            result.state.value,
            duration_text,
        )
        return
    code = "" if result.error_code is None else f" [{result.error_code.value}]"
    device_log.error(
        "device %d/%d: %s%s (%s): %s",
        index,
        total,
        result.state.value,
        code,
        duration_text,
        result.message or "no detail",
    )


def _close_quietly(session: DeviceSession) -> UpgradeError | None:
    """关闭会话；锁释放失败作为警告返回，不让它掩盖设备结果。"""
    try:
        session.close()
    except UpgradeError as exc:
        return exc
    return None


__all__ = ["BatchManager"]
