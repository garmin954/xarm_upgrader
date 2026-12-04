"""``CancellationService`` 的安全取消语义测试。

取消只设置标志；只有调用方在安全边界显式检查时才抛异常。SIGINT 处理器
在离开上下文后必须恢复，否则会污染同进程内的其他调用。
"""

from __future__ import annotations

import signal

import pytest

from xarm_upgrader.application.cancellation_service import (
    CancellationService,
    CancellationToken,
)
from xarm_upgrader.domain.exceptions import UpgradeCancelled


def test_token_starts_uncancelled_and_raises_after_cancel() -> None:
    token = CancellationToken()
    assert token.is_cancelled is False
    token.raise_if_cancelled("safe")

    token.cancel("operator pressed Ctrl+C")

    assert token.is_cancelled is True
    with pytest.raises(UpgradeCancelled) as caught:
        token.raise_if_cancelled("safe")
    assert caught.value.stage == "safe"
    assert "Ctrl+C" in str(caught.value)


def test_sigint_only_sets_the_flag_and_is_restored() -> None:
    service = CancellationService()
    previous = signal.getsignal(signal.SIGINT)

    with service.install_sigint_handler() as token:
        signal.raise_signal(signal.SIGINT)
        assert token.is_cancelled is True
        # 处理器只设置标志，不抛 KeyboardInterrupt。
        assert signal.getsignal(signal.SIGINT) is not previous

    assert signal.getsignal(signal.SIGINT) is previous


def test_handler_is_restored_when_the_block_raises() -> None:
    service = CancellationService()
    previous = signal.getsignal(signal.SIGINT)

    with pytest.raises(RuntimeError), service.install_sigint_handler():
        raise RuntimeError("boom")

    assert signal.getsignal(signal.SIGINT) is previous


def test_sigint_does_not_interrupt_work_in_progress() -> None:
    """处理器只设标志：模拟"烧写中的远端命令"不会被客户端强杀。"""
    service = CancellationService()
    with service.install_sigint_handler() as token:
        signal.raise_signal(signal.SIGINT)
        # 这里相当于仍在等待 flash.py 返回；没有异常被抛出。
        assert token.is_cancelled is True

    with pytest.raises(UpgradeCancelled):
        token.raise_if_cancelled("next module")
