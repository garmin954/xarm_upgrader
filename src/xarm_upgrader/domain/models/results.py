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
    #: 安装阶段远端输出的末尾若干行（已脱敏）；用于诊断，不参与成功判定。
    output_tail: tuple[str, ...] = ()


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
    #: 操作员取消（Ctrl+C）。取消不是设备失败，但批次**没有完成**：
    #: 未尝试的 IP 不在 ``devices`` 里，因此不能只靠"所有设备都成功"判断
    #: 整体成功——否则取消也可能返回退出码 0。
    cancelled: bool = False

    @property
    def succeeded(self) -> bool:
        return not self.cancelled and all(device.succeeded for device in self.devices)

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
