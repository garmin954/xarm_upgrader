"""Upgrade plans, items, and installation reports."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import ConfigurationError
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.version import Version


@dataclass(frozen=True, slots=True)
class InstallStep:
    """One auditable step of a module installation."""

    name: str
    exit_status: int | None = None
    succeeded: bool = True
    message: str | None = None


@dataclass(frozen=True, slots=True)
class InstallReport:
    """Result returned by every upgrader implementation."""

    item: UpgradeItemType
    started_at: datetime
    finished_at: datetime
    package_path: Path
    package_sha256: str | None = None
    steps: tuple[InstallStep, ...] = ()
    version_before: Version | None = None
    version_after: Version | None = None
    requires_reboot_verification: bool = False
    failure_step: str | None = None
    error_code: ErrorCode | None = None
    reason: str | None = None
    warnings: tuple[str, ...] = ()

    @property
    def duration_s(self) -> float:
        return (self.finished_at - self.started_at).total_seconds()


@dataclass(slots=True)
class UpgradeItem:
    """Mutable per-device module state held by the orchestrator."""

    item: UpgradeItemType
    target_version: Version
    current_version: Version | None = None
    package: Package | None = None
    state: ModuleState = ModuleState.PENDING
    report: InstallReport | None = None
    #: 仅 Servo 使用：逐轴当前版本。其它模块为空元组。
    #: ``current_version`` 只在**所有轴相同**时才填一个代表值；轴版本不一致时
    #: 保持 ``None``，避免报告里出现"看起来整个模块是一个版本"的假象。
    axis_versions: tuple[AxisVersion, ...] = ()


@dataclass(slots=True)
class UpgradePlan:
    """A fully validated plan; no writes have happened when this exists.

    ``warnings`` 只放**异常但未阻断**的情况（例如设备返回了可用但可疑的
    数据）。正常的校验结果写进 ``notes``：把"包里有 3 个成员"这类信息塞进
    warnings，会让操作员学会忽略 warnings。

    ``versions`` 是构建计划时读到的**版本快照**。安装阶段需要它（End IO
    判定 Boot ID、报告记录安装前版本），但安装阶段**不得重新读设备**：
    重读会产生第二个版本来源，计划与实际执行就可能对不上。计划里的判定
    与安装时的上下文必须来自同一次读取。
    """

    device: DeviceInfo
    items: tuple[UpgradeItem, ...]
    versions: DeviceVersions = field(default_factory=DeviceVersions)
    requires_reboot: bool = False
    warnings: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def item_for(self, item: UpgradeItemType) -> UpgradeItem:
        for upgrade_item in self.items:
            if upgrade_item.item is item:
                return upgrade_item
        msg = f"upgrade plan has no item {item.value!r}"
        raise KeyError(msg)


@dataclass(frozen=True, slots=True)
class UpgradeContext:
    """Injected dependencies and immutable data for one module install."""

    device: DeviceInfo
    versions: DeviceVersions
    target_version: Version
    package_root: Path
    flash_tool_dir: Path
    command_timeout_s: float
    transfer_timeout_s: float
    flash_retry: int
    cancellation: CancellationCheck
    dry_run: bool = False

    def __post_init__(self) -> None:
        # AGENTS.md rule 9: automatic driver flash retries stay at zero until
        # the hardware team confirms a new policy in writing.
        if self.flash_retry != 0:
            raise ConfigurationError(
                "flash_retry must be 0 in the initial release",
                stage="configuration",
            )
