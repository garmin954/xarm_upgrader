"""下发一次 ``sudo reboot`` 并等待设备重连恢复。

重启会主动断开 SSH，命令退出码不可靠，就绪与否只由能否重新连上决定；
探测顺序由 ``DeviceSession.wait_until_ready()`` 负责。每次调用只下发一次，
等待失败即失败。``reboot()`` 使会话失效，避免把未重启误判为已恢复。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.exceptions import ConfigurationError, RemoteCommandError
from xarm_upgrader.domain.exceptions import ConnectionError as DeviceConnectionError
from xarm_upgrader.domain.ports import RebootableSession
from xarm_upgrader.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter

#: 重启命令本身失败时可能出现的异常。
#: 设备重启断开 SSH，Paramiko 通常抛 EOFError/OSError，socket 层抛
#: ConnectionError/TimeoutError；这些都属于"预期内的连接中断"。
_REBOOT_DROP_EXCEPTIONS: tuple[type[BaseException], ...] = (
    DeviceConnectionError,
    RemoteCommandError,
    OSError,
    TimeoutError,
    EOFError,
)


@dataclass(frozen=True, slots=True)
class RebootOutcome:
    """一次整机重启的结果。

    ``attempted`` 与 ``ready`` 分开记录，避免"命令发出去了"被当成"设备回来了"。
    """

    attempted: bool
    ready: bool
    waited_s: float
    connection_dropped: bool = False
    reason: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.attempted and self.ready


class RebootService:
    """下发一次 ``sudo reboot`` 并等待设备恢复。

    ``clock`` 可注入以便测试使用虚拟时间；生产默认 ``time.monotonic``。
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        *,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._clock = clock
        self._reporter = reporter

    def reboot_once_and_wait(
        self,
        session: RebootableSession,
        *,
        timeout_s: float,
        cancellation: CancellationCheck | None = None,
    ) -> RebootOutcome:
        """下发一次重启并等待恢复；``timeout_s`` 是等待重连的总时限，必须为正。

        取消只在重启命令下发前检查：命令一旦发出，中断客户端不会让设备更快
        恢复，反而可能留下无法确认的状态。等待结束后由调用方决定是否因取消
        而放弃后续模块。
        """
        if timeout_s <= 0:
            raise ConfigurationError(
                f"reboot wait timeout must be positive, got {timeout_s}",
                stage="reboot",
            )
        if cancellation is not None:
            cancellation.raise_if_cancelled("reboot")

        started = self._clock()
        dropped = False
        try:
            session.reboot()
        except _REBOOT_DROP_EXCEPTIONS:
            # 连接中断是重启的预期表现，不视为失败；判断权交给重连等待。
            dropped = True
        self._reporter.for_device(session.ip, "reboot").info(
            "reboot command sent (connection_dropped=%s); waiting up to %.0fs for reconnect",
            dropped,
            timeout_s,
        )

        remaining = timeout_s - (self._clock() - started)
        if remaining <= 0:
            return RebootOutcome(
                attempted=True,
                ready=False,
                waited_s=self._clock() - started,
                connection_dropped=dropped,
                reason="the reboot command consumed the whole wait budget",
            )

        try:
            ready = session.wait_until_ready(remaining)
        except _REBOOT_DROP_EXCEPTIONS as exc:
            # 等待期间仍连不上：不重试重启，直接返回失败。
            # 保留异常文本，便于区分网络中断、超时等不同原因。
            detail = str(exc).strip()
            cause = type(exc).__name__ if not detail else f"{type(exc).__name__}: {detail}"
            return RebootOutcome(
                attempted=True,
                ready=False,
                waited_s=self._clock() - started,
                connection_dropped=dropped,
                reason=f"device did not become ready ({cause})",
            )

        waited = self._clock() - started
        if not ready:
            return RebootOutcome(
                attempted=True,
                ready=False,
                waited_s=waited,
                connection_dropped=dropped,
                reason="device did not become reachable within the reboot wait timeout",
            )
        return RebootOutcome(
            attempted=True,
            ready=True,
            waited_s=waited,
            connection_dropped=dropped,
        )


__all__ = ["RebootOutcome", "RebootService"]
