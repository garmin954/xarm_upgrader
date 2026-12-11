"""Serial batch boundary."""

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
from xarm_upgrader.domain.models.results import BatchResult, DeviceUpgradeResult
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.progress import (
    DEFAULT_PROGRESS_REPORTER,
    ProgressEvent,
    ProgressLevel,
    ProgressLogger,
    ProgressReporter,
)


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
        """按输入顺序逐台执行；单台失败继续下一台，取消则停止。

        ``cancellation`` 缺省时使用一个永不会取消的令牌。CLI 会安装
        SIGINT 处理器并传入同一个令牌（Phase 5 的取消接线）。
        """
        # 批次开始时间：设备结果和批次汇总的耗时都以它为基准。
        started = utcnow()
        # CLI 会传入同一个取消令牌；直接调用 API 时缺省为“永不取消”。
        token = cancellation or CancellationToken()
        # 只收集实际尝试过的设备；取消后未启动的 IP 不进入结果列表。
        devices: list[DeviceUpgradeResult] = []
        # 会话关闭或锁释放失败不覆盖设备结果，但要进入批次 warnings。
        warnings: list[str] = []
        cancelled = False

        total = len(request.ips)
        # 批次日志用 "-" 作为伪 IP，和设备级日志区分。
        self._reporter.for_device("-").emit(
            ProgressEvent(
                name="batch.start",
                fields=(
                    ("devices", str(total)),
                    ("config", str(request.config.config_path)),
                ),
            )
        )

        # 严格按输入顺序逐台执行：这里是同步循环，下一台必须等上一台结束。
        for index, ip in enumerate(request.ips, start=1):
            device_log = self._reporter.for_device(ip)
            # 启动新设备前检查取消：取消后不再建立新连接，也不创建新会话。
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
            # 先置 None，保证 finally 能区分“尚未创建会话”和“创建后失败”。
            session = None
            device_log.emit(ProgressEvent(name="device.start", index=index, total=total))
            try:
                # factory.open() 只构造未连接会话；真正的 SSH/SDK 连接由
                # orchestrator 的预检完成。每台设备都新建会话，绝不复用。
                session = self._factory.open(ip, config=request.config)
                # 单设备完整流程：预检→计划→锁→模块→重启→复检→清理。
                # 预期错误已在 orchestrator 内转成 DeviceUpgradeResult；这里
                # 主要兜底工厂构造阶段逃逸出来的 UpgradeAbort。
                result = self._orchestrator.upgrade_device(session, request, cancellation=token)
            except UpgradeAbort as exc:
                # 取消不是设备故障：当前设备记 STOPPED，并阻止后续 IP 启动。
                # 其余错误只影响当前设备，记录后继续下一台；批次退出码会
                # 体现本次失败。状态映射统一交给 ResultService。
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
                )
            finally:
                # 无论成功、失败还是取消，都必须关闭会话并释放设备锁。
                # 关闭失败只追加批次警告，不能覆盖已经得到的 result。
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

            # 到这里 result 一定已赋值；先记录并输出设备最终状态。
            devices.append(result)
            _log_device_result(device_log, index, total, result)
            # STOPPED 是唯一会阻止后续 IP 启动的状态；FAILED/BLOCKED 继续下一台。
            if result.state is DeviceState.STOPPED:
                cancelled = True
                break

        # 取消也可能在最后一台设备执行期间到达；循环结束后仍要反映到批次结果。
        if token.is_cancelled:
            cancelled = True
        finished = utcnow()
        # BatchResult 只聚合实际尝试过的设备；warnings 含关闭/锁释放问题。
        batch = self._results.batch(
            tuple(devices),
            started_at=started,
            finished_at=finished,
            warnings=tuple(warnings),
            cancelled=cancelled,
        )
        # 汇总日志和返回值使用同一个 BatchResult，避免两处口径不一致。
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
            # 最终审计记录：明确写出升级由 Ctrl+C/调用方终止，以及还有多少
            # 设备没有启动。放在 batch.finish 之后，日志的最后一条即为终止原因。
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
    """输出设备级最终状态；失败时带错误码与失败模块。

    最终设备结果是默认级别下唯一的一条 ERROR；把失败模块名带进来，这样
    既保留模块上下文，又不需要模块层再打印一条重复的长错误。取消仍用
    WARNING，避免控制台误读为设备故障。
    """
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
    """生成最终取消记录：谁终止、处理到哪、还剩多少未启动。"""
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
    """关闭会话；锁释放失败作为警告返回，不让它掩盖设备结果。"""
    try:
        session.close()
    except UpgradeAbort as exc:
        return exc
    return None


__all__ = ["BatchManager"]
