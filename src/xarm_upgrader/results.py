"""公开 SDK 结果契约：所有操作结果模型与依赖的稳定值类型。

第三方接入方应从 ``xarm_upgrader`` 或本模块导入这些类型，不要依赖内部
application/domain 子模块路径。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import UpgradeAbort
from xarm_upgrader.domain.models.device import AxisVersion, DeviceVersions
from xarm_upgrader.domain.models.lock import LockRecord, LockState
from xarm_upgrader.domain.models.version import Version


@dataclass(frozen=True, slots=True)
class ModuleResult:
    """单台设备运行中单个模块的最终状态。"""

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
    """批次中单台控制器的最终状态。"""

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
    """一次串行运行中处理的所有 IP 的汇总结果。"""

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


@dataclass(frozen=True, slots=True)
class DeviceRebootResult:
    """一台控制器的主动重启结果。"""

    ip: str
    attempted: bool = False
    ready: bool = False
    waited_s: float = 0.0
    error_code: ErrorCode | None = None
    message: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.attempted and self.ready and self.error_code is None


@dataclass(frozen=True, slots=True)
class RebootCommandResult:
    """一次主动重启发起的汇总。"""

    devices: tuple[DeviceRebootResult, ...]
    warnings: tuple[str, ...] = ()
    cancelled: bool = False

    @property
    def succeeded(self) -> bool:
        return not self.cancelled and all(device.succeeded for device in self.devices)

    @property
    def ready_devices(self) -> tuple[DeviceRebootResult, ...]:
        return tuple(device for device in self.devices if device.succeeded)


@dataclass(frozen=True, slots=True)
class DeviceUnlockResult:
    """一台控制器的锁检查/删除结果。"""

    ip: str
    lock_state: LockState | None = None
    record: LockRecord | None = None
    removed: bool = False
    requires_confirmation: bool = False
    error_code: ErrorCode | None = None
    message: str | None = None

    @property
    def succeeded(self) -> bool:
        if self.error_code is not None:
            return False
        if self.lock_state is LockState.ABSENT:
            return True
        return self.removed


@dataclass(frozen=True, slots=True)
class UnlockCommandResult:
    """一次解锁命令的汇总。"""

    devices: tuple[DeviceUnlockResult, ...]
    warnings: tuple[str, ...] = ()
    cancelled: bool = False

    @property
    def succeeded(self) -> bool:
        return not self.cancelled and all(device.succeeded for device in self.devices)


@dataclass(frozen=True, slots=True)
class DeviceCurrentVersions:
    """一台控制器的当前版本读取结果。"""

    ip: str
    versions: DeviceVersions | None = None
    error_code: ErrorCode | None = None
    message: str | None = None
    warnings: tuple[str, ...] = ()
    temporary_enable_used: bool = False

    @property
    def succeeded(self) -> bool:
        return self.error_code is None and self.versions is not None


@dataclass(frozen=True, slots=True)
class CurrentVersionsResult:
    """一次当前版本读取的汇总结果。"""

    devices: tuple[DeviceCurrentVersions, ...]
    warnings: tuple[str, ...] = ()
    cancelled: bool = False

    @property
    def succeeded(self) -> bool:
        return not self.cancelled and all(device.succeeded for device in self.devices)


__all__ = [
    "AxisVersion",
    "BatchResult",
    "CurrentVersionsResult",
    "DeviceCurrentVersions",
    "DeviceRebootResult",
    "DeviceState",
    "DeviceUnlockResult",
    "DeviceUpgradeResult",
    "DeviceVersions",
    "ErrorCode",
    "LockRecord",
    "LockState",
    "ModuleResult",
    "ModuleState",
    "RebootCommandResult",
    "UnlockCommandResult",
    "UpgradeAbort",
    "UpgradeItemType",
    "Version",
]
