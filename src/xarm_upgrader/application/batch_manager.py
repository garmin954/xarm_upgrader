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

        for ip in request.ips:
            if token.is_cancelled:
                cancelled = True
                break
            session = None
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

            devices.append(result)
            if result.state is DeviceState.STOPPED:
                # 取消是唯一会阻止后续 IP 启动的情况。
                cancelled = True
                break

        if token.is_cancelled:
            cancelled = True
        return self._results.batch(
            tuple(devices),
            started_at=started,
            finished_at=utcnow(),
            warnings=tuple(warnings),
            cancelled=cancelled,
        )


def _close_quietly(session: DeviceSession) -> UpgradeError | None:
    """关闭会话；锁释放失败作为警告返回，不让它掩盖设备结果。"""
    try:
        session.close()
    except UpgradeError as exc:
        return exc
    return None


__all__ = ["BatchManager"]
