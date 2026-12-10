"""Application-owned ports that depend on configuration.

设备端口在 ``domain/ports.py``；``DeviceFactory`` 需要 ``AppConfig``，因此
放在 Application 层，避免 Domain 反向依赖配置。
"""

from __future__ import annotations

from typing import Protocol

from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.ports import DeviceSession


class DeviceFactory(Protocol):
    """Create a disconnected session for one IP."""

    def open(self, ip: str, *, config: AppConfig) -> DeviceSession: ...


__all__ = ["DeviceFactory"]
