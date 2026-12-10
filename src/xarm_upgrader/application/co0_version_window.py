"""CO0 版本读取窗口。

预检（``PreflightService``）和重启后复检（``VerificationService``）都需要在
控制器未使能时临时把 CO0 置高，以便读取 servo/end_io 版本。两处的
“置高 → 轮询读取 → 超时 → 恢复”此前各写一遍；本模块把它收成一个上下文
管理器，保证：

* 进入时保存并置高 CO0；置高失败也会尝试恢复；
* 预检可在身份读取后调用 ``reopen()`` 重新打开版本窗口；
* 读取按固定间隔重试，直到成功或超时；
* 退出时必定恢复 CO0 原值，恢复失败向上抛出；
* 不调用 ``motion_enable`` / ``set_mode`` / ``set_state``，不使能、不运动。

读取动作由调用方以 ``read_versions`` 可调用对象传入：预检传
``session.read_versions``，复检传带 Studio 严格模式的读取函数。这样窗口
只负责 CO0 生命周期和重试时序，不依赖具体会话实现。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from types import TracebackType

from xarm_upgrader.domain.exceptions import UpgradeError
from xarm_upgrader.domain.models.device import DeviceVersions
from xarm_upgrader.domain.ports import VerificationOutputControl

#: CO0 置高后等待版本可读的默认时限。
CO0_VERSION_TIMEOUT_S = 30.0
#: CO0 置高后重试读取版本的默认间隔。
CO0_VERSION_POLL_S = 0.5


class Co0VersionWindow:
    """在 CO0 高电平窗口内轮询读取版本；退出时恢复原值。"""

    def __init__(
        self,
        read_versions: Callable[[], DeviceVersions],
        output: VerificationOutputControl,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        timeout_s: float = CO0_VERSION_TIMEOUT_S,
        poll_s: float = CO0_VERSION_POLL_S,
        on_retry: Callable[[UpgradeError], None] | None = None,
    ) -> None:
        self._read_versions = read_versions
        self._output = output
        self._clock = clock
        self._sleep = sleep
        self._timeout_s = timeout_s
        self._poll_s = poll_s
        self._on_retry = on_retry

    def __enter__(self) -> Co0VersionWindow:
        """置高 CO0；置高失败时也尝试恢复，再抛出原异常。"""
        try:
            self._output.set_high()
        except BaseException:
            # 与原先 finally 的语义一致：只要可能写过 CO0，就恢复一次。
            # 如果恢复本身失败，恢复异常会覆盖置高异常，由调用方阻断。
            self._output.restore()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """无论读取成功、失败还是取消，都恢复 CO0 原值。"""
        del exc_type, exc, traceback
        self._output.restore()

    def reopen(self) -> None:
        """身份读取后重新打开 servo/end_io 版本窗口。"""
        self._output.reopen()

    def read(self) -> DeviceVersions:
        """轮询读取版本，直到成功或超时；超时抛出最后一次错误。"""
        started = self._clock()
        last_error: UpgradeError | None = None
        while True:
            try:
                return self._read_versions()
            except UpgradeError as exc:
                last_error = exc
                if self._on_retry is not None:
                    self._on_retry(exc)
            if self._clock() - started >= self._timeout_s:
                assert last_error is not None
                raise last_error
            self._sleep(self._poll_s)


__all__ = [
    "CO0_VERSION_POLL_S",
    "CO0_VERSION_TIMEOUT_S",
    "Co0VersionWindow",
]
