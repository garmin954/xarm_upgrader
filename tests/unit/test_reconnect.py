"""重连探测测试。

不连接任何真实地址：TCP 探测用 ``127.0.0.1`` 上一个临时监听的端口，
未监听端口用平台分配的关闭端口；其余探测全部是假函数。
"""

from __future__ import annotations

import socket

import pytest

from xarm_upgrader.domain.exceptions import ConfigurationError, UpgradeCancelled
from xarm_upgrader.infrastructure.network.reconnect import (
    ReconnectReport,
    tcp_port_open,
    wait_until_ready,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeCancellation:
    def __init__(self, cancelled: bool = False) -> None:
        self._cancelled = cancelled

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled

    def raise_if_cancelled(self, stage: str) -> None:
        if self._cancelled:
            raise UpgradeCancelled(f"cancelled at {stage}", stage=stage)


def _recording_probe(result: bool, calls: list[int], clock: FakeClock, delay: float = 0.0):
    def probe() -> bool:
        calls.append(1)
        clock.advance(delay)
        return result

    return probe


def _flaky_probe(results: list[bool], calls: list[int]):
    """按 ``results`` 依次返回；用尽后一直返回最后一个值。"""
    iterator = iter(results)

    def probe() -> bool:
        calls.append(1)
        try:
            return next(iterator)
        except StopIteration:
            return results[-1]

    return probe


# ---------------------------------------------------------------------------
# TCP 探测
# ---------------------------------------------------------------------------


def test_tcp_probe_succeeds_on_listening_port() -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        assert tcp_port_open("127.0.0.1", port, timeout_s=1.0) is True
    finally:
        server.close()


def test_tcp_probe_fails_on_closed_port() -> None:
    probe_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe_socket.bind(("127.0.0.1", 0))
    port = probe_socket.getsockname()[1]
    probe_socket.close()

    assert tcp_port_open("127.0.0.1", port, timeout_s=0.5) is False


@pytest.mark.parametrize(
    ("host", "port", "timeout_s"),
    [
        ("127.0.0.1", 22, 0.0),
        ("127.0.0.1", 22, -1.0),
        ("", 22, 1.0),
        ("127.0.0.1", 0, 1.0),
        ("127.0.0.1", 70000, 1.0),
    ],
)
def test_tcp_probe_rejects_invalid_parameters(host: str, port: int, timeout_s: float) -> None:
    with pytest.raises(ConfigurationError):
        tcp_port_open(host, port, timeout_s=timeout_s)


# ---------------------------------------------------------------------------
# 轮询骨架
# ---------------------------------------------------------------------------


def test_all_probes_pass_immediately() -> None:
    clock = FakeClock()
    calls: list[int] = []
    probes = [
        ("tcp22", _recording_probe(True, calls, clock)),
        ("ssh", _recording_probe(True, calls, clock)),
        ("studio", _recording_probe(True, calls, clock)),
        ("sdk", _recording_probe(True, calls, clock)),
    ]

    report = wait_until_ready(probes, timeout_s=60.0, clock=clock, sleep=clock.advance)

    assert isinstance(report, ReconnectReport)
    assert report.ready is True
    assert report.attempts == 1
    assert report.failed_probe is None
    # 四个探测各执行一次，且顺序固定
    assert len(calls) == 4


def test_probes_run_in_declared_order() -> None:
    clock = FakeClock()
    order: list[str] = []

    def probe(name: str, result: bool):
        def run() -> bool:
            order.append(name)
            return result

        return run

    probes = [
        ("tcp22", probe("tcp22", True)),
        ("ssh", probe("ssh", False)),
        ("studio", probe("studio", True)),
        ("sdk", probe("sdk", True)),
    ]

    report = wait_until_ready(
        probes, timeout_s=10.0, poll_interval_s=1.0, clock=clock, sleep=clock.advance
    )

    assert report.ready is False
    assert report.failed_probe == "ssh"
    # 第一次轮询到 ssh 失败即停，不继续 studio/sdk；随后每次轮询都从头开始
    assert report.attempts > 1
    first_round = order[: order.index("ssh") + 1]
    assert first_round == ["tcp22", "ssh"]


def test_failure_restarts_from_first_probe() -> None:
    """任一探测失败后，下一轮从第一项重新开始，不从失败项续起。"""
    clock = FakeClock()
    order: list[str] = []
    state = {"tcp_ok": True, "ssh_ok": False}

    def tcp() -> bool:
        order.append("tcp")
        return state["tcp_ok"]

    def ssh() -> bool:
        order.append("ssh")
        if state["ssh_ok"]:
            return True
        state["ssh_ok"] = True
        return False

    report = wait_until_ready(
        [("tcp22", tcp), ("ssh", ssh)],
        timeout_s=60.0,
        poll_interval_s=1.0,
        clock=clock,
        sleep=clock.advance,
    )

    assert report.ready is True
    assert order == ["tcp", "ssh", "tcp", "ssh"]


def test_timeout_returns_last_failed_probe() -> None:
    clock = FakeClock()
    calls: list[int] = []

    report = wait_until_ready(
        [("sdk", _recording_probe(False, calls, clock))],
        timeout_s=10.0,
        poll_interval_s=5.0,
        clock=clock,
        sleep=clock.advance,
    )

    assert report.ready is False
    assert report.failed_probe == "sdk"
    assert report.waited_s <= 10.0
    assert len(calls) >= 2


def test_probe_exception_counts_as_not_ready() -> None:
    clock = FakeClock()
    calls: list[int] = []

    def raising() -> bool:
        calls.append(1)
        raise ConnectionRefusedError("refused")

    report = wait_until_ready(
        [("ssh", raising)],
        timeout_s=5.0,
        poll_interval_s=2.5,
        clock=clock,
        sleep=clock.advance,
    )

    assert report.ready is False
    assert report.failed_probe == "ssh"
    assert calls


def test_unexpected_probe_exception_propagates() -> None:
    clock = FakeClock()

    def buggy() -> bool:
        raise ValueError("bug in probe")

    with pytest.raises(ValueError):
        wait_until_ready(
            [("sdk", buggy)],
            timeout_s=5.0,
            poll_interval_s=1.0,
            clock=clock,
            sleep=clock.advance,
        )


def test_empty_probe_list_is_configuration_error() -> None:
    with pytest.raises(ConfigurationError):
        wait_until_ready([], timeout_s=10.0)


@pytest.mark.parametrize(
    ("timeout_s", "poll_interval_s"),
    [(0.0, 1.0), (-1.0, 1.0), (10.0, 0.0), (10.0, -1.0), (5.0, 10.0)],
)
def test_invalid_timing_parameters(timeout_s: float, poll_interval_s: float) -> None:
    clock = FakeClock()
    with pytest.raises(ConfigurationError):
        wait_until_ready(
            [("sdk", lambda: True)],
            timeout_s=timeout_s,
            poll_interval_s=poll_interval_s,
            clock=clock,
            sleep=clock.advance,
        )


def test_cancellation_stops_polling() -> None:
    clock = FakeClock()
    calls: list[int] = []

    with pytest.raises(UpgradeCancelled):
        wait_until_ready(
            [("sdk", _recording_probe(False, calls, clock))],
            timeout_s=600.0,
            poll_interval_s=1.0,
            cancellation=FakeCancellation(cancelled=True),  # type: ignore[arg-type]
            clock=clock,
            sleep=clock.advance,
        )
    assert calls == []


def test_time_is_bounded_even_with_zero_delay_clock() -> None:
    """时钟不前进时靠次数上限退出，不能忙等。"""
    calls = {"count": 0}

    def probe() -> bool:
        calls["count"] += 1
        return False

    report = wait_until_ready(
        [("sdk", probe)],
        timeout_s=1.0,
        poll_interval_s=0.5,
        clock=lambda: 0.0,
        sleep=lambda _seconds: None,
    )

    assert report.ready is False
    assert calls["count"] == 10_000


def test_ready_probe_does_not_sleep() -> None:
    clock = FakeClock()
    sleeps: list[float] = []

    report = wait_until_ready(
        [("sdk", lambda: True)],
        timeout_s=60.0,
        poll_interval_s=5.0,
        clock=clock,
        sleep=sleeps.append,
    )

    assert report.ready is True
    assert sleeps == []
