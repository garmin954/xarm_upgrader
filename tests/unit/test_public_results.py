"""公开 SDK 结果契约的导出与旧路径兼容测试。"""

from __future__ import annotations

import xarm_upgrader as sdk
from xarm_upgrader import results as public_results
from xarm_upgrader.application.current_versions_command import (
    CurrentVersionsResult,
    DeviceCurrentVersions,
)
from xarm_upgrader.application.reboot_command import DeviceRebootResult, RebootCommandResult
from xarm_upgrader.application.unlock_command import DeviceUnlockResult, UnlockCommandResult
from xarm_upgrader.domain.exceptions import UpgradeAbort as DomainUpgradeAbort
from xarm_upgrader.domain.models.lock import LockRecord as DomainLockRecord
from xarm_upgrader.domain.models.lock import LockState as DomainLockState
from xarm_upgrader.domain.models.results import (
    BatchResult as LegacyBatchResult,
)
from xarm_upgrader.domain.models.results import (
    DeviceUpgradeResult as LegacyDeviceUpgradeResult,
)
from xarm_upgrader.domain.models.results import (
    ModuleResult as LegacyModuleResult,
)

PUBLIC_CONTRACT_NAMES = (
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
)


def test_package_root_and_results_module_export_same_contract() -> None:
    for name in PUBLIC_CONTRACT_NAMES:
        assert hasattr(public_results, name), name
        assert getattr(sdk, name) is getattr(public_results, name), name


def test_dependency_types_are_reexported_from_domain() -> None:
    assert public_results.LockRecord is DomainLockRecord
    assert public_results.LockState is DomainLockState
    assert public_results.UpgradeAbort is DomainUpgradeAbort


def test_legacy_internal_result_paths_keep_identity() -> None:
    assert LegacyBatchResult is public_results.BatchResult
    assert LegacyDeviceUpgradeResult is public_results.DeviceUpgradeResult
    assert LegacyModuleResult is public_results.ModuleResult
    assert RebootCommandResult is public_results.RebootCommandResult
    assert DeviceRebootResult is public_results.DeviceRebootResult
    assert UnlockCommandResult is public_results.UnlockCommandResult
    assert DeviceUnlockResult is public_results.DeviceUnlockResult
    assert CurrentVersionsResult is public_results.CurrentVersionsResult
    assert DeviceCurrentVersions is public_results.DeviceCurrentVersions


def test_domain_models_package_legacy_attribute_lookup() -> None:
    import xarm_upgrader.domain.models as legacy_models

    assert legacy_models.BatchResult is public_results.BatchResult
    assert legacy_models.DeviceUpgradeResult is public_results.DeviceUpgradeResult
    assert legacy_models.ModuleResult is public_results.ModuleResult
