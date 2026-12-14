"""应用层与升级器共享的取消边界约定。"""

from __future__ import annotations

from typing import Protocol


class CancellationCheck(Protocol):
    """传入可执行 I/O 组件的只读取消视图。

    实现只能在此翻转标志；只能在调用方定义的安全边界抛出 ``UpgradeCancelled``。
    """

    @property
    def is_cancelled(self) -> bool: ...

    @property
    def reason(self) -> str | None:
        """取消原因；未取消或调用方未提供时为 ``None``。

        最终批次日志会把它写进“升级由谁终止”的记录，便于审计。
        """
        ...

    def raise_if_cancelled(self, stage: str) -> None: ...
