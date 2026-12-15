"""包的公开导出。

作为 SDK 导入时不得修改解释器全局设置；禁止写字节码只放在
``upgrade.py`` / ``python -m xarm_upgrader`` 入口。

公开结果契约由 ``xarm_upgrader.results`` 拥有，并在包根重新导出；
第三方接入方不需要依赖内部 application/domain 模块路径。
"""

from xarm_upgrader._version import __version__
from xarm_upgrader.api import run_upgrade
from xarm_upgrader.results import (
    ArmModel,
    AxisVersion,
    BatchResult,
    ControllerModel,
    CurrentVersionsResult,
    DeviceCurrentVersions,
    DeviceRebootResult,
    DeviceState,
    DeviceUnlockResult,
    DeviceUpgradeResult,
    DeviceVersions,
    ErrorCode,
    LockRecord,
    LockState,
    ModuleResult,
    ModuleState,
    RebootCommandResult,
    UnlockCommandResult,
    UpgradeAbort,
    UpgradeItemType,
    Version,
)
from xarm_upgrader.upgrader import XarmUpgrader

__all__ = [
    "ArmModel",
    "AxisVersion",
    "BatchResult",
    "ControllerModel",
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
    "XarmUpgrader",
    "__version__",
    "run_upgrade",
]
