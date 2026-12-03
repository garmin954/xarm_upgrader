"""Public enums for the domain layer."""

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.enums.version import VersionDecision

__all__ = [
    "Architecture",
    "ArmModel",
    "ControllerModel",
    "DeviceState",
    "ErrorCode",
    "ModuleState",
    "UpgradeItemType",
    "VersionDecision",
]
