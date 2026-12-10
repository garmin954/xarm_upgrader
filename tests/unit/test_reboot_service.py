"""``RebootService`` 的单元测试。

全部使用假会话与虚拟时钟：不连接设备、不执行 ``sudo reboot``。
"""

from __future__ import annotations

import pytest

from xarm_upgrader.application.reboot_service import RebootOutcome, RebootService
from xarm_upgrader.domain.exceptions import ConfigurationError, RemoteCommandError, UpgradeCancelled
from xarm_upgrader.domain.exceptions import ConnectionError as DeviceConnectionError


class FakeClock:
    """虚拟单调时钟；``advance`` 用于模拟等待耗时。"""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeSession:
    """记录 ``reboot`` / ``wait_until_ready`` 调用。"""

    def __init__(
        self,
        *,
        reboot_error: BaseException | None = None,
        ready: bool = True,
        wait_error: BaseException | None = None,
        wait_duration_s: float = 0.0,
        clock: FakeClock | None = None,
    ) -> None:
        self.ip = "192.168.1.76"
        self.reboot_calls = 0
        self.wait_calls: list[float] = []
        self._reboot_error = reboot_error
        self._ready = ready
        self._wait_error = wait_error
        self._wait_duration_s = wait_duration_s
        self._clock = clock or FakeClock()

    def reboot(self) -> None:
        self.reboot_calls += 1
        if self._reboot_error is not None:
            raise self._reboot_error

    def wait_until_ready(self, timeout_s: float) -> bool:
        self.wait_calls.append(timeout_s)
        self._clock.advance(self._wait_duration_s)
        if self._wait_error is not None:
            raise self._wait_error
        return self._ready


class FakeCancellation:
    def __init__(self, cancelled: bool = False) -> None:
        self._cancelled = cancelled

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled

    def raise_if_cancelled(self, stage: str) -> None:
        if self._cancelled:
            raise UpgradeCancelled(f"cancelled at {stage}", stage=stage)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def _service(clock: FakeClock) -> RebootService:
    return RebootService(clock=clock)


def test_reboot_then_wait_succeeds(clock: FakeClock) -> None:
    session = FakeSession(clock=clock, wait_duration_s=30.0)

    outcome = _service(clock).reboot_once_and_wait(session, timeout_s=180.0)  # type: ignore[arg-type]

    assert isinstance(outcome, RebootOutcome)
    assert outcome.attempted is True
    assert outcome.ready is True
    assert outcome.succeeded is True
    assert session.reboot_calls == 1
    assert len(session.wait_calls) == 1
    # 等待预算 = 总时限 - 重启命令耗时（此处命令不耗时）
    assert session.wait_calls[0] == pytest.approx(180.0)
    assert outcome.waited_s == pytest.approx(30.0)


def test_reboot_is_issued_exactly_once(clock: FakeClock) -> None:
    """不重试重启：一次调用只下发一次。"""
    session = FakeSession(clock=clock, ready=False)

    _service(clock).reboot_once_and_wait(session, timeout_s=60.0)  # type: ignore[arg-type]

    assert session.reboot_calls == 1


def test_connection_drop_during_reboot_is_not_a_failure(clock: FakeClock) -> None:
    """设备重启断开 SSH 属正常；只要随后能连上就算成功。"""
    session = FakeSession(clock=clock, reboot_error=EOFError("connection closed by remote host"))

    outcome = _service(clock).reboot_once_and_wait(session, timeout_s=180.0)  # type: ignore[arg-type]

    assert outcome.succeeded is True
    assert outcome.connection_dropped is True
    assert session.wait_calls


@pytest.mark.parametrize(
    "error",
    [
        EOFError("eof"),
        OSError("socket closed"),
        TimeoutError("timed out"),
        DeviceConnectionError("ssh channel closed"),
    ],
)
def test_all_expected_drop_exceptions_are_tolerated(clock: FakeClock, error: BaseException) -> None:
    session = FakeSession(clock=clock, reboot_error=error)

    outcome = _service(clock).reboot_once_and_wait(session, timeout_s=180.0)  # type: ignore[arg-type]

    assert outcome.connection_dropped is True
    assert outcome.succeeded is True


def test_unexpected_exception_propagates(clock: FakeClock) -> None:
    """非连接类异常不能被静默吞掉。"""
    session = FakeSession(clock=clock, reboot_error=ValueError("bug"))

    with pytest.raises(ValueError):
        _service(clock).reboot_once_and_wait(session, timeout_s=180.0)  # type: ignore[arg-type]


def test_not_ready_is_failure(clock: FakeClock) -> None:
    session = FakeSession(clock=clock, ready=False)

    outcome = _service(clock).reboot_once_and_wait(session, timeout_s=120.0)  # type: ignore[arg-type]

    assert outcome.attempted is True
    assert outcome.ready is False
    assert outcome.succeeded is False
    assert "reboot wait timeout" in (outcome.reason or "")


def test_wait_exception_is_failure_without_retry(clock: FakeClock) -> None:
    session = FakeSession(clock=clock, wait_error=TimeoutError("still down"))

    outcome = _service(clock).reboot_once_and_wait(session, timeout_s=120.0)  # type: ignore[arg-type]

    assert outcome.ready is False
    assert "TimeoutError" in (outcome.reason or "")
    assert "still down" in (outcome.reason or ""), "原因文本必须保留，便于现场定位"
    assert session.reboot_calls == 1


def test_remote_command_error_while_rebooting_is_treated_as_a_drop(
    clock: FakeClock,
) -> None:
    """H28：重启命令拿不到退出码是设备断连的预期表现，继续等待恢复。"""
    session = FakeSession(
        clock=clock,
        reboot_error=RemoteCommandError(
            "remote command did not return an exit status",
            stage="ssh",
        ),
        ready=True,
    )

    outcome = _service(clock).reboot_once_and_wait(session, timeout_s=120.0)  # type: ignore[arg-type]

    assert outcome.attempted is True
    assert outcome.ready is True
    assert outcome.connection_dropped is True
    assert session.reboot_calls == 1


def test_timeout_must_be_positive(clock: FakeClock) -> None:
    session = FakeSession(clock=clock)
    service = _service(clock)

    for bad in (0.0, -1.0):
        with pytest.raises(ConfigurationError):
            service.reboot_once_and_wait(session, timeout_s=bad)  # type: ignore[arg-type]
    assert session.reboot_calls == 0


def test_cancellation_is_checked_before_reboot(clock: FakeClock) -> None:
    """取消只在命令下发前检查：设备没被重启，可安全停止。"""
    session = FakeSession(clock=clock)

    with pytest.raises(UpgradeCancelled):
        _service(clock).reboot_once_and_wait(
            session,
            timeout_s=180.0,
            cancellation=FakeCancellation(cancelled=True),  # type: ignore[arg-type]
        )
    assert session.reboot_calls == 0


def test_no_cancellation_mid_wait(clock: FakeClock) -> None:
    """命令已发出后不再中途放弃等待，避免留下无法确认的状态。"""
    cancellation = FakeCancellation(cancelled=False)
    session = FakeSession(clock=clock, wait_duration_s=100.0)
    service = _service(clock)

    outcome = service.reboot_once_and_wait(
        session,
        timeout_s=180.0,
        cancellation=cancellation,  # type: ignore[arg-type]
    )
    # 等待期间把标志翻转为已取消，也不会中断本次等待
    cancellation._cancelled = True

    assert outcome.succeeded is True
    assert session.reboot_calls == 1


def test_reboot_command_consuming_budget_fails_without_waiting(clock: FakeClock) -> None:
    """重启命令耗时超过总预算时，不再等待，直接失败。"""

    class SlowRebootSession(FakeSession):
        def reboot(self) -> None:
            super().reboot()
            self._clock.advance(200.0)

    session = SlowRebootSession(clock=clock)

    outcome = _service(clock).reboot_once_and_wait(session, timeout_s=180.0)  # type: ignore[arg-type]

    assert outcome.attempted is True
    assert outcome.ready is False
    assert session.wait_calls == []
    assert "whole wait budget" in (outcome.reason or "")


def test_wait_receives_remaining_budget(clock: FakeClock) -> None:
    """传给 ``wait_until_ready`` 的是扣除重启命令耗时后的剩余时间。"""

    class SlowRebootSession(FakeSession):
        def reboot(self) -> None:
            super().reboot()
            self._clock.advance(15.0)

    session = SlowRebootSession(clock=clock)

    _service(clock).reboot_once_and_wait(session, timeout_s=180.0)  # type: ignore[arg-type]

    assert session.wait_calls == [pytest.approx(165.0)]


def test_outcome_succeeded_requires_both_flags() -> None:
    assert RebootOutcome(attempted=True, ready=True, waited_s=1.0).succeeded is True
    assert RebootOutcome(attempted=False, ready=True, waited_s=0.0).succeeded is False
    assert RebootOutcome(attempted=True, ready=False, waited_s=1.0).succeeded is False


def test_ready_but_connection_never_dropped_is_recorded(clock: FakeClock) -> None:
    """命令正常返回、设备立即可用：记录为未断连，供编排层判断是否需要复检。"""
    session = FakeSession(clock=clock, ready=True)

    outcome = _service(clock).reboot_once_and_wait(session, timeout_s=60.0)  # type: ignore[arg-type]

    assert outcome.succeeded is True
    assert outcome.connection_dropped is False


def test_session_is_not_closed_by_reboot_service(clock: FakeClock) -> None:
    """重启服务不关闭会话；关闭由编排层负责，避免掩盖升级错误。"""
    closed: list[bool] = []

    class TrackingSession(FakeSession):
        def close(self) -> None:
            closed.append(True)

    session = TrackingSession(clock=clock)
    _service(clock).reboot_once_and_wait(session, timeout_s=60.0)  # type: ignore[arg-type]

    assert closed == []


def test_default_clock_is_monotonic() -> None:
    """默认使用单调时钟，不受系统时间调整影响。"""
    service = RebootService()
    import time

    assert service._clock is time.monotonic
