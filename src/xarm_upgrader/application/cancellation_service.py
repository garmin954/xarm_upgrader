"""Cooperative cancellation used only at explicit safe boundaries."""

from __future__ import annotations

import signal
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType

from xarm_upgrader.domain.exceptions import UpgradeCancelled


class CancellationToken:
    """A simple, single-threaded cancellation flag."""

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
        """Request cancellation; safe to call from a signal handler."""
        self._cancelled = True
        self._reason = reason

    def raise_if_cancelled(self, stage: str) -> None:
        """Raise only when the caller is at a documented safe boundary."""
        if self._cancelled:
            raise UpgradeCancelled(
                self._reason or "upgrade cancelled",
                stage=stage,
            )


class CancellationService:
    """Owns a token and, optionally, the SIGINT handler for one run."""

    def __init__(self, token: CancellationToken | None = None) -> None:
        self._token = token or CancellationToken()

    @property
    def token(self) -> CancellationToken:
        return self._token

    @contextmanager
    def install_sigint_handler(self) -> Iterator[CancellationToken]:
        """Set the flag on Ctrl+C instead of interrupting boot/Ymodem I/O.

        The previous handler is restored on exit. Raising the typed error is
        left to ``raise_if_cancelled`` at a safe boundary.
        """

        def _handle_sigint(signum: int, frame: FrameType | None) -> None:
            del signum, frame
            self._token.cancel("operator pressed Ctrl+C")

        previous = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, _handle_sigint)
        try:
            yield self._token
        finally:
            signal.signal(signal.SIGINT, previous)
