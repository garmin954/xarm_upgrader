"""只在显式安全边界生效的协作式取消。"""

from __future__ import annotations

import os
import signal
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import FrameType

from xarm_upgrader.domain.exceptions import UpgradeCancelled

#: 写进令牌和最终结果的稳定原因；日志与报告都依赖这段英文文本。
CTRL_C_REASON = "operator pressed Ctrl+C"

#: 第一次 Ctrl+C 的即时提示。必须立即告诉操作员：按键已被识别、当前步骤
#: 会继续完成、停止发生在下一个安全边界，且远端烧写不会被客户端中断。
#: 文本不带前缀和换行；控制台与日志各自负责格式，避免两边出现不同的措辞。
_CTRL_C_WAITING = (
    "Cancellation requested: waiting for the current step to finish before stopping. "
    "The run stops at the next safe boundary; remote flashing and boot/Ymodem "
    "transfers are not interrupted. Do not force-kill this process."
)

#: 重复按键的提示。仍然只设置标志，绝不升级为强制中止。
_CTRL_C_WAITING_AGAIN = (
    "Already waiting for the current step to finish; the run will stop at the next "
    "safe boundary. Force-killing is not supported."
)


class CancellationToken:
    """单线程取消标志；信号处理器只翻转标志，不抛异常。"""

    def __init__(self) -> None:
        self._cancelled = False
        self._reason: str | None = None

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled

    @property
    def reason(self) -> str | None:
        return self._reason

    def cancel(self, reason: str) -> None:
        """请求取消；可在信号处理器中安全调用。"""
        self._cancelled = True
        self._reason = reason

    def raise_if_cancelled(self, stage: str) -> None:
        """只在调用方定义的安全边界抛出 ``UpgradeCancelled``。"""
        if self._cancelled:
            raise UpgradeCancelled(
                self._reason or "upgrade cancelled",
                stage=stage,
            )


class CancellationService:
    """持有取消令牌，并可选地管理一次运行的 SIGINT 处理器。"""

    def __init__(
        self,
        token: CancellationToken | None = None,
        *,
        notify: Callable[[str], None] | None = None,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self._token = token or CancellationToken()
        #: ``notify`` 与 ``log`` 都在信号处理器内执行，必须立即返回且不得
        #: 抛异常。``notify`` 默认写 stderr；``log`` 是额外的日志落点，
        #: CLI 传入 ``LoggingRun.log_signal``，它直接写文件、不获取 logging 锁。
        self._notify = notify or _write_to_stderr
        self._log = log

    @property
    def token(self) -> CancellationToken:
        return self._token

    @contextmanager
    def install_sigint_handler(self) -> Iterator[CancellationToken]:
        """捕获 Ctrl+C：立即提示，并只在安全边界停止。

        第一次按键立即打印“等待当前步骤完成”；重复按键只提示仍在等待。
        处理器绝不抛 ``KeyboardInterrupt``，也不强杀 Boot/Ymodem 或远端烧写；
        真正的停止由调用方的 ``raise_if_cancelled`` 在安全边界执行。
        离开上下文时恢复原处理器。
        """

        def _handle_sigint(signum: int, frame: FrameType | None) -> None:
            del signum, frame
            already_waiting = self._token.is_cancelled
            self._token.cancel(CTRL_C_REASON)
            # 先置标志再提示：即使提示写入失败，取消语义也已经生效。
            message = _CTRL_C_WAITING_AGAIN if already_waiting else _CTRL_C_WAITING
            self._notify(message)
            if self._log is not None:
                self._log(message)

        previous = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, _handle_sigint)
        try:
            yield self._token
        finally:
            signal.signal(signal.SIGINT, previous)


def _write_to_stderr(message: str) -> None:
    """信号处理器内的立即输出，不获取 Python 流锁。

    SIGINT 可能正好打断一次日志写入；在处理器里调用 ``logging`` 或
    ``print`` 会再次申请同一个流锁，存在死锁风险。这里直接写文件描述符。
    没有 ``fileno`` 的流（测试或调用方替换了 ``sys.stderr``）才退回
    ``print``。
    """
    notice = f"\n[Ctrl+C] {message}\n"
    try:
        fd = sys.stderr.fileno()
    except (AttributeError, OSError, ValueError):
        print(notice, file=sys.stderr, end="", flush=True)
        return
    try:
        os.write(fd, notice.encode("utf-8", "replace"))
    except OSError:
        # 控制台已关闭等情况下，信号处理器不能抛异常中断主流程。
        return


__all__ = ["CTRL_C_REASON", "CancellationService", "CancellationToken"]
