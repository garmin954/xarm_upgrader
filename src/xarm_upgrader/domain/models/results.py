"""Immutable batch, device, and module result models."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.models.version import Version


@dataclass(frozen=True, slots=True)
class ModuleResult:
    """Final state of one module in one device run."""

    item: UpgradeItemType
    state: ModuleState
    current_version: Version | None = None
    target_version: Version | None = None
    verified_version: Version | None = None
    error_code: ErrorCode | None = None
    message: str | None = None


@dataclass(frozen=True, slots=True)
class DeviceUpgradeResult:
    """Final state of one controller in a batch."""

    ip: str
    state: DeviceState
    modules: tuple[ModuleResult, ...] = ()
    error_code: ErrorCode | None = None
    message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None

    @property
    def succeeded(self) -> bool:
        return self.state in (DeviceState.SUCCESS, DeviceState.NO_UPGRADE_REQUIRED)

    @property
    def duration_s(self) -> float | None:
        if self.started_at is None or self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()


@dataclass(frozen=True, slots=True)
class BatchResult:
    """Aggregate result for all IPs processed in one serial run."""

    devices: tuple[DeviceUpgradeResult, ...]
    started_at: datetime | None = None
    finished_at: datetime | None = None
    warnings: tuple[str, ...] = field(default=())

    @property
    def succeeded(self) -> bool:
        return all(device.succeeded for device in self.devices)

    @property
    def successful_devices(self) -> tuple[DeviceUpgradeResult, ...]:
        return tuple(device for device in self.devices if device.succeeded)

    @property
    def failed_devices(self) -> tuple[DeviceUpgradeResult, ...]:
        return tuple(device for device in self.devices if not device.succeeded)

    @property
    def duration_s(self) -> float | None:
        if self.started_at is None or self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()
