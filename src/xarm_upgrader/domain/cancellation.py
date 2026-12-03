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

    def raise_if_cancelled(self, stage: str) -> None: ...
