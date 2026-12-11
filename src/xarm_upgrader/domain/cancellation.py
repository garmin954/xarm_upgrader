"""Cancellation boundary contract shared by application and upgraders."""

from __future__ import annotations

from typing import Protocol


class CancellationCheck(Protocol):
    """Read-only cancellation view passed into I/O-capable components.

    Implementations must only flip a flag here. They must raise
    ``UpgradeCancelled`` solely at a caller-defined safe boundary.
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
