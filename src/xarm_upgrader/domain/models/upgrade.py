"""Upgrade plans, items, and installation reports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import ConfigurationError
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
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


@dataclass(slots=True)
class UpgradePlan:
    """A fully validated plan; no writes have happened when this exists."""

    device: DeviceInfo
    items: tuple[UpgradeItem, ...]
    requires_reboot: bool = False
    warnings: tuple[str, ...] = ()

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
