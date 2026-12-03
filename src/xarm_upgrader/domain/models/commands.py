"""Remote command result returned by device adapters."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RemoteCommandResult:
    """Sanitised output of one remote command.

    The raw command line is intentionally not stored: it may contain a
    password or token that must never reach reports or logs.
    """

    exit_status: int
    stdout: str = ""
    stderr: str = ""

    @property
    def succeeded(self) -> bool:
        return self.exit_status == 0
