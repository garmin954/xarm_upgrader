"""DG1000 identity helpers.

The live SDK adapter is ported in Phase 1.5. This module only applies the
verified local rules; axis count comes from the SDK and is not inferred here.
"""

from __future__ import annotations

from xarm_upgrader.domain.enums.device import ControllerModel
from xarm_upgrader.domain.models.device import DeviceInfo
from xarm_upgrader.domain.policies.identity import (
    controller_model_from_sn,
    validate_arm_sn,
    validate_controller_sn,
    validate_device_identity,
)


def validate_dg1000_identity(device: DeviceInfo) -> DeviceInfo:
    """Validate a DG1000 device snapshot before preflight continues."""
    validate_device_identity(device)
    return device


__all__ = [
    "ControllerModel",
    "controller_model_from_sn",
    "validate_arm_sn",
    "validate_controller_sn",
    "validate_dg1000_identity",
]
