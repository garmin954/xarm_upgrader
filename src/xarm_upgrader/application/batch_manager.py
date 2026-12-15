"""批次边界：逐台串行执行，隔离单台失败。"""

from __future__ import annotations

from xarm_upgrader.application.cancellation_service import (
    CTRL_C_REASON,
    CancellationToken,
)
from xarm_upgrader.application.failure_policy import FailurePhase, is_cancellation
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.application.result_service import ResultService, utcnow
from xarm_upgrader.application.upgrade_orchestrator import UpgradeOrchestrator
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import UpgradeAbort
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.progress import (
    DEFAULT_PROGRESS_REPORTER,
    ProgressEvent,
    ProgressLevel,
    ProgressLogger,
    ProgressReporter,
)
from xarm_upgrader.results import BatchResult, DeviceUpgradeResult


class BatchManager:
    """按输入顺序逐台执行，绝不并发。

    单台失败只影响该设备；只有操作员取消才阻止后续 IP。每台设备都新建
    会话，并在 ``finally`` 中关闭；关闭失败只记入批次警告。
    """

    def __init__(
        self,
        factory: DeviceFactory,
        orchestrator: UpgradeOrchestrator,
        results: ResultService | None = None,
        *,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._factory = factory
        self._orchestrator = orchestrator
        self._results = results or ResultService()
        self._reporter = reporter

    def run(
        self,
        request: BatchRequest,
        *,
        cancellation: CancellationCheck | None = None,
    ) -> BatchResult:
        """执行整个批次；单台失败继续，取消则停止。

        ``cancellation`` 缺省为永不取消的令牌；CLI 传入同一个 SIGINT 令牌。
        """
        # 批次与设备耗时的共同起点。
        started = utcnow()
        # 缺省令牌：直接调用 API 时不会取消。
        token = cancellation or CancellationToken()
        # 只记录实际启动过的设备。
        devices: list[DeviceUpgradeResult] = []
        # 关闭或释放锁失败只记警告。
        warnings: list[str] = []
        cancelled = False

        total = len(request.ips)
        # "-" 是批次级伪 IP。
        self._reporter.for_device("-").emit(
            ProgressEvent(
                name="batch.start",
                fields=(
                    ("devices", str(total)),
                    ("config", str(request.config.config_path)),
                ),
            )
        )

        # 同步串行：下一台必须等上一台结束。
        for index, ip in enumerate(request.ips, start=1):
            device_log = self._reporter.for_device(ip)
            # 取消后不再创建新会话。
            if token.is_cancelled:
                cancelled = True
                device_log.emit(
                    ProgressEvent(
                        name="device.not_started",
                        level="warning",
                        index=index,
                        total=total,
                    )
                )
                break
            # None 表示会话尚未创建。
            session = None
            device_log.emit(ProgressEvent(name="device.start", index=index, total=total))
            try:
                # open() 只构造未连接会话；连接由预检完成，且每台新建。
                session = self._factory.open(ip, config=request.config)
                # 单设备流程见 UpgradeOrchestrator；这里兜底 open() 抛出的中止。
                result = self._orchestrator.upgrade_device(session, request, cancellation=token)
            except UpgradeAbort as exc:
                # 取消不是设备故障；其余错误只影响当前设备。
                cancelled = is_cancellation(exc)
                modules = self._results.unplanned_modules(
                    request.config,
                    message=(
                        "not planned: cancelled before device setup"
                        if cancelled
                        else "not planned: device setup failed"
                    ),
                )
                result = self._results.failure_device(
                    ip,
                    exc,
                    phase=FailurePhase.DEVICE_SETUP,
                    modules=modules,
                    started_at=started,
                    identity=exc.device,
                )
            finally:
                # 始终关闭会话并释放锁；失败不覆盖结果。
                if session is not None:
                    close_error = _close_quietly(session)
                    if close_error is not None:
                        warnings.append(
                            f"{ip}: closing the session or releasing the device lock "
                            f"failed: {close_error}"
                        )
                        device_log.emit(
                            ProgressEvent(
                                name="device.close_failed",
                                level="warning",
                                detail=str(close_error),
                            )
                        )

            # result 此时一定已赋值。
            devices.append(result)
            _log_device_result(device_log, index, total, result)
            # 只有 STOPPED 会阻止后续 IP。
            if result.state is DeviceState.STOPPED:
                cancelled = True
                break

        # 取消也可能在最后一台执行期间到达。
        if token.is_cancelled:
            cancelled = True
        finished = utcnow()
        # 只聚合实际尝试过的设备。
        batch = self._results.batch(
            tuple(devices),
            started_at=started,
            finished_at=finished,
            warnings=tuple(warnings),
            cancelled=cancelled,
        )
        # 日志与返回值共用同一个 BatchResult。
        self._reporter.for_device("-").emit(
            ProgressEvent(
                name="batch.finish",
                duration_s=batch.duration_s,
                fields=(
                    ("succeeded", str(len(batch.successful_devices))),
                    ("total", str(len(devices))),
                    ("cancelled", str(batch.cancelled)),
                ),
            )
        )
        if cancelled:
            # 最终审计记录；放在 batch.finish 之后，保证它是最后一条日志。
            self._reporter.for_device("-").emit(
                ProgressEvent(
                    name="batch.cancelled",
                    level="warning",
                    detail=_cancellation_summary(token, len(devices), total),
                    fields=(
                        ("processed", str(len(devices))),
                        ("not_started", str(total - len(devices))),
                    ),
                )
            )
        return batch


def _log_device_result(
    device_log: ProgressLogger,
    index: int,
    total: int,
    result: DeviceUpgradeResult,
) -> None:
    """输出设备最终状态；失败时带错误码与失败模块。"""
    level: ProgressLevel
    if result.state is DeviceState.STOPPED:
        level = "warning"
    elif result.succeeded:
        level = "info"
    else:
        level = "error"
    failed_items = [
        module.item.value for module in result.modules if module.state is ModuleState.FAILED
    ]
    device_log.emit(
        ProgressEvent(
            name="device.finish",
            level=level,
            index=index,
            total=total,
            state=result.state.value,
            duration_s=result.duration_s,
            error_code=None if result.error_code is None else result.error_code.value,
            detail=result.message,
            fields=(("failed_modules", ", ".join(failed_items)),),
        )
    )


def _cancellation_summary(token: CancellationCheck, processed: int, total: int) -> str:
    """生成最终取消记录：原因、已处理数、未启动数。"""
    if token.reason == CTRL_C_REASON:
        cause = "the operator pressing Ctrl+C"
    elif token.reason:
        cause = f"cancellation requested by the caller ({token.reason})"
    else:
        cause = "cancellation requested by the caller"
    return (
        f"upgrade terminated by {cause}; {processed}/{total} device(s) processed, "
        f"{total - processed} not started"
    )


def _close_quietly(session: DeviceSession) -> UpgradeAbort | None:
    """关闭会话；失败时返回异常，由调用方记警告。"""
    try:
        session.close()
    except UpgradeAbort as exc:
        return exc
    return None


__all__ = ["BatchManager"]
