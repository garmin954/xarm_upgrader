"""Remote command execution contract used by device adapters."""

from __future__ import annotations

from typing import Protocol

from xarm_upgrader.domain.models.commands import RemoteCommandResult


class CommandRunner(Protocol):
    """Run an already-constructed remote command safely.

    Credentials must be supplied through sudo stdin or a credential helper,
    never embedded in the command string or logs.
    """

    def run(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult: ...
