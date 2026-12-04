"""Protocols that isolate the domain and application from concrete I/O."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions


class DeviceSession(Protocol):
    """One connected controller.

    Implementations live in ``devices`` and adapt SSH/SFTP/SDK details. The
    application never touches a third-party device library directly.
    """

    @property
    def ip(self) -> str: ...

    def connect(self, timeout_s: float) -> None: ...

    def close(self) -> None: ...

    def read_identity(self) -> DeviceInfo: ...

    def read_architecture(self) -> Architecture: ...

    def read_versions(self) -> DeviceVersions: ...

    def read_strict_versions(self) -> DeviceVersions:
        """读取全部版本；任何一项（含 Studio）失败都抛异常。

        重启后复检必须用这个：此时不能把读取失败当作"无需升级"。
        """
        ...

    def upload_file(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
    ) -> None: ...

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult: ...

    def reboot(self) -> None: ...

    def wait_until_ready(self, timeout_s: float) -> bool: ...

    def acquire_upgrade_lock(self) -> None: ...

    def release_upgrade_lock(self) -> None: ...


__all__ = ["CancellationCheck", "DeviceSession"]
