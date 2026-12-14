"""重连就绪探测：按固定顺序逐项检查设备是否恢复可用。

顺序为 TCP 22 → SSH 执行 true → 18333（Studio ws）→ SDK connect() 成功；
本模块只提供通用轮询骨架与 TCP 探测，其余探测由调用方注入。

前一项通过才检查后一项，任一项失败都从第一项重来；轮询有次数上限并在
每次轮询间检查取消标志。本模块只判断设备是否恢复，不发送任何命令。
"""

from __future__ import annotations

import socket
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.exceptions import ConfigurationError

#: 单次探测被视为"尚未就绪"的异常。
#: 连接被拒绝、超时、主机不可达都属于设备尚未恢复的正常表现。
_NOT_READY_EXCEPTIONS: tuple[type[BaseException], ...] = (
    ConnectionError,
    OSError,
    TimeoutError,
)

#: 轮询次数上限；即使时钟不前进也能退出。
_MAX_POLL_ATTEMPTS = 10_000


@dataclass(frozen=True, slots=True)
class ReconnectReport:
    """一次重连等待的结果。

    ``failed_probe`` 记录最后一次失败的探测名，便于定位卡在哪一步；成功时
    为 ``None``。
    """

    ready: bool
    waited_s: float
    attempts: int
    failed_probe: str | None = None


def tcp_port_open(host: str, port: int, *, timeout_s: float) -> bool:
    """TCP 连接探测：能建立连接返回 ``True``，否则 ``False``。

    只做连接与立即关闭，不发送任何数据。``timeout_s`` 必须为正。
    """
    if timeout_s <= 0:
        raise ConfigurationError(
            f"probe timeout must be positive, got {timeout_s}",
            stage="reconnect",
        )
    if not host or not 0 < port < 65536:
        raise ConfigurationError(
            f"invalid probe target {host!r}:{port}",
            stage="reconnect",
        )
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except _NOT_READY_EXCEPTIONS:
        return False


def wait_until_ready(
    probes: Sequence[tuple[str, Callable[[], bool]]],
    *,
    timeout_s: float,
    poll_interval_s: float = 5.0,
    cancellation: CancellationCheck | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> ReconnectReport:
    """按顺序轮询探测项，直到全部通过或超时。

    ``probes`` 是 ``(名称, 无参可调用)`` 序列；可调用返回 ``True`` 表示该项
    通过，返回 ``False`` 或抛连接类异常表示尚未就绪。

    参数校验：``timeout_s`` 必须为正，``poll_interval_s`` 必须为正且不超过
    ``timeout_s``（否则单次等待就可能吃掉全部预算）。
    """
    if not probes:
        raise ConfigurationError(
            "at least one reconnect probe is required",
            stage="reconnect",
        )
    if timeout_s <= 0:
        raise ConfigurationError(
            f"reconnect timeout must be positive, got {timeout_s}",
            stage="reconnect",
        )
    if poll_interval_s <= 0:
        raise ConfigurationError(
            f"poll interval must be positive, got {poll_interval_s}",
            stage="reconnect",
        )
    if poll_interval_s > timeout_s:
        raise ConfigurationError(
            f"poll interval {poll_interval_s} exceeds the reconnect timeout {timeout_s}",
            stage="reconnect",
        )

    started = clock()
    attempts = 0
    failed_probe: str | None = None

    while attempts < _MAX_POLL_ATTEMPTS:
        attempts += 1
        if cancellation is not None:
            cancellation.raise_if_cancelled("reconnect")

        failed_probe = None
        for name, probe in probes:
            if _probe_passes(probe):
                continue
            failed_probe = name
            break

        if failed_probe is None:
            return ReconnectReport(
                ready=True,
                waited_s=clock() - started,
                attempts=attempts,
            )

        elapsed = clock() - started
        if elapsed >= timeout_s:
            break
        # 最后一次轮询后不再 sleep，避免无谓地拖满超时。
        remaining = timeout_s - elapsed
        sleep(min(poll_interval_s, remaining))

    return ReconnectReport(
        ready=False,
        waited_s=clock() - started,
        attempts=attempts,
        failed_probe=failed_probe,
    )


def _probe_passes(probe: Callable[[], bool]) -> bool:
    """执行一次探测；连接类异常视为"尚未就绪"，其它异常照常抛出。"""
    try:
        return bool(probe())
    except _NOT_READY_EXCEPTIONS:
        return False


__all__ = ["ReconnectReport", "tcp_port_open", "wait_until_ready"]
