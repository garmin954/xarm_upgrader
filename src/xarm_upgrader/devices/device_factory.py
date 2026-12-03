"""Per-device session factory seam."""

from __future__ import annotations

from typing import Protocol

from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.exceptions import UpgradeNotImplementedError
from xarm_upgrader.domain.ports import DeviceSession


class DeviceFactory(Protocol):
    """Create a disconnected session for one IP."""

    def open(self, ip: str, *, config: AppConfig) -> DeviceSession: ...


class PendingDeviceFactory:
    """Phase 1 placeholder; no socket, SSH, or SDK connection is opened."""

    def open(self, ip: str, *, config: AppConfig) -> DeviceSession:
        raise UpgradeNotImplementedError(
            "device session creation is not implemented in the Phase 1 skeleton",
            stage="device",
        )
