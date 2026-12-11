"""``CancellationService`` 的安全取消语义测试。

取消只设置标志；只有调用方在安全边界显式检查时才抛异常。SIGINT 处理器
必须立即给出可见反馈，但不得抛 ``KeyboardInterrupt`` 或强杀远端步骤。
"""

from __future__ import annotations

import signal

import pytest

from xarm_upgrader.application.cancellation_service import (
    CTRL_C_REASON,
    CancellationService,
    CancellationToken,
)
from xarm_upgrader.domain.exceptions import UpgradeCancelled


def test_token_starts_uncancelled_and_raises_after_cancel() -> None:
    token = CancellationToken()
    assert token.is_cancelled is False
    token.raise_if_cancelled("safe")

    token.cancel(CTRL_C_REASON)

    assert token.is_cancelled is True
    with pytest.raises(UpgradeCancelled) as caught:
        token.raise_if_cancelled("safe")
    assert caught.value.stage == "safe"
    assert "Ctrl+C" in str(caught.value)


def test_sigint_prints_immediately_and_only_sets_the_flag() -> None:
    """第一次按键立即打印等待说明，但仍然只设置标志。"""
    notices: list[str] = []
    service = CancellationService(notify=notices.append)
    previous = signal.getsignal(signal.SIGINT)

    with service.install_sigint_handler() as token:
        signal.raise_signal(signal.SIGINT)
        assert token.is_cancelled is True
        # 处理器只设置标志，不抛 KeyboardInterrupt。
        assert signal.getsignal(signal.SIGINT) is not previous

    assert signal.getsignal(signal.SIGINT) is previous
    assert len(notices) == 1
    assert "Cancellation requested" in notices[0]
    assert "current step" in notices[0]
    assert "next safe boundary" in notices[0]
    assert "not interrupted" in notices[0]


def test_sigint_notice_is_sent_to_the_log_sink_too() -> None:
    """同一条提示既写控制台，也交给日志落点。"""
    notices: list[str] = []
    logged: list[str] = []
    service = CancellationService(notify=notices.append, log=logged.append)

    with service.install_sigint_handler() as token:
        signal.raise_signal(signal.SIGINT)
        assert token.is_cancelled is True

    assert logged == notices
    assert "next safe boundary" in logged[0]


def test_second_sigint_reports_that_it_is_already_waiting() -> None:
    """重复按键只提示仍在等待，不升级为强制中止。"""
    notices: list[str] = []
    service = CancellationService(notify=notices.append)

    with service.install_sigint_handler() as token:
        signal.raise_signal(signal.SIGINT)
        signal.raise_signal(signal.SIGINT)
        assert token.is_cancelled is True

    assert len(notices) == 2
    assert "Already waiting" in notices[1]
    assert "Force-killing is not supported" in notices[1]


def test_default_notice_goes_to_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """默认通知写入 stderr，操作员无需等待下一个日志事件。"""
    service = CancellationService()

    with service.install_sigint_handler() as token:
        signal.raise_signal(signal.SIGINT)
        assert token.is_cancelled is True

    captured = capsys.readouterr()
    assert "Ctrl+C" in captured.err
    assert "next safe boundary" in captured.err


def test_handler_is_restored_when_the_block_raises() -> None:
    service = CancellationService(notify=lambda _message: None)
    previous = signal.getsignal(signal.SIGINT)

    with pytest.raises(RuntimeError), service.install_sigint_handler():
        raise RuntimeError("boom")

    assert signal.getsignal(signal.SIGINT) is previous


def test_sigint_does_not_interrupt_work_in_progress() -> None:
    """处理器只设标志：模拟“烧写中的远端命令”不会被客户端强杀。"""
    service = CancellationService(notify=lambda _message: None)
    with service.install_sigint_handler() as token:
        signal.raise_signal(signal.SIGINT)
        # 这里相当于仍在等待 flash.py 返回；没有异常被抛出。
        assert token.is_cancelled is True

    with pytest.raises(UpgradeCancelled):
        token.raise_if_cancelled("next module")
