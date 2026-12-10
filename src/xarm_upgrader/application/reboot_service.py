"""控制器整机重启与重连等待。

对应 ``docs/ARCHITECTURE.md §9`` 与 ``docs/REUSE_MAP.md §10``：

1. 下发 ``sudo reboot``。命令抛异常或连接中断都属正常：设备重启会主动断开
   SSH，``sudo reboot`` 往往拿不到返回码，因此**不能用命令退出码判断重启
   是否生效**。
2. 在 ``timeout_s`` 内等待设备重新可用。探测顺序（TCP 22 → SSH ``true`` →
   18333 → SDK ``connect()``）由 ``DeviceSession.wait_until_ready()`` 负责；
   本层不直接开 socket，因为 Application 层不实现传输细节。
3. 就绪与否**只由设备能否重新连上决定**。旧项目 ``firmware.py:428-447``
   无论结果都置 ``reboot_result=True``，且完全没有等待；这里补上等待。
4. 不重试重启。每次调用只下发一次；等待失败就是失败，交回编排层记录。

**已知限制**：如果设备根本没重启（例如 ``sudo reboot`` 因权限或密码失败），
而 ``wait_until_ready()`` 在同一个仍存活的会话上立即返回 ``True``，本服务无法
区分"重启很快"与"从未重启"。真正的检测依赖 Phase 2 的会话实现：
``reboot()`` 必须让会话失效，``wait_until_ready()`` 必须重新建立连接。
这是 ``DeviceSession`` 的契约，本层不靠字符串匹配或日志猜测。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from xarm_upgrader.application.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.exceptions import ConfigurationError, RemoteCommandError
from xarm_upgrader.domain.exceptions import ConnectionError as DeviceConnectionError
from xarm_upgrader.domain.ports import RebootableSession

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
        """下发一次重启并等待恢复。

        ``timeout_s`` 是**等待重连**的总时限，必须为正。

        取消只在重启命令下发**之前**检查：命令一旦发出，中断客户端不会让
        设备更快恢复，反而可能留下无法确认的状态。等待结束后由调用方决定
        是否因取消而放弃后续模块（``UPGRADE_FLOW.md §4``）。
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
