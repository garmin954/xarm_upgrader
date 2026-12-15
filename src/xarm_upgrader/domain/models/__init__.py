"""领域模型导出。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import (
    InstallReport,
    InstallStep,
    UpgradeContext,
    UpgradeItem,
    UpgradePlan,
)
from xarm_upgrader.domain.models.version import Version

if TYPE_CHECKING:
    from xarm_upgrader.results import BatchResult, DeviceUpgradeResult, ModuleResult

__all__ = [
    "AxisVersion",
    "BatchResult",
    "DeviceInfo",
    "DeviceUpgradeResult",
    "DeviceVersions",
    "InstallReport",
    "InstallStep",
    "ModuleResult",
    "Package",
    "RemoteCommandResult",
    "UpgradeContext",
    "UpgradeItem",
    "UpgradePlan",
    "Version",
]


def __getattr__(name: str) -> object:
    """兼容旧路径 ``xarm_upgrader.domain.models.results`` 的延迟导出。"""
    if name in {"BatchResult", "DeviceUpgradeResult", "ModuleResult"}:
        from xarm_upgrader import results as public_results

        return getattr(public_results, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
