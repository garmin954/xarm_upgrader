"""SSH/SFTP transport contract.

No Paramiko implementation is included in Phase 1. Any future implementation
must omit the old project's ``report_que``, known_hosts deletion, hardcoded
password, and unbounded commands.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from xarm_upgrader.domain.models.commands import RemoteCommandResult


class SshTransport(Protocol):
    """One SSH connection with explicit timeouts on every operation."""

    def connect(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        timeout_s: float,
    ) -> None:
        """Connect; implementations must never log ``password``."""
        ...

    def execute(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        """Run one synchronous command with a hard timeout."""
        ...

    def upload(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
    ) -> None:
        """Upload synchronously; partial transfers are failures."""
        ...

    def close(self) -> None:
        """Close the connection without masking an earlier upgrade error."""
        ...
