"""Device identity validation derived from verified old-tool behavior.

The XF/XI/XS1305 axis-count mapping is confirmed from the xArm SDK source
(``xarm/x3/xarm.py``: ``axis_map = {5: 'F', 6: 'I', 7: 'S'}``), but XS1305 has
not been sampled on hardware. This module still does not derive axis counts
from the SN: the live SDK ``xarm.axis`` is authoritative and must be
cross-checked against the SN prefix by the identity layer.
"""

from __future__ import annotations

import re

from xarm_upgrader.domain.enums.device import ArmModel, ControllerModel
from xarm_upgrader.domain.exceptions import DeviceIdentityError
from xarm_upgrader.domain.models.device import DeviceInfo

_ARM_SN_PATTERN = re.compile(r"[A-Za-z0-9]{14}")
_BLOCKED_CONTROLLER_SNS = frozenset({"", "XX0000"})
_CONTROLLER_PREFIXES = frozenset({"DL", "DG"})
_CONTROLLER_FAMILY = "100"
RECOGNIZED_ARM_MODELS: frozenset[ArmModel] = frozenset(
    {ArmModel.XF1305, ArmModel.XI1305, ArmModel.XS1305}
)


def validate_arm_sn(arm_sn: str) -> str:
    """Require the 14-character alphanumeric arm SN used by the old tool."""
    if _ARM_SN_PATTERN.fullmatch(arm_sn) is None:
        raise DeviceIdentityError(
            "arm SN must be 14 ASCII alphanumeric characters",
            stage="identity",
        )
    return arm_sn


def validate_controller_sn(controller_sn: str) -> str:
    """Reject empty and placeholder controller SNs before any operation."""
    if controller_sn in _BLOCKED_CONTROLLER_SNS:
        raise DeviceIdentityError(
            "controller SN is empty or a placeholder",
            stage="identity",
        )
    return controller_sn


def controller_model_from_sn(controller_sn: str) -> ControllerModel:
    """Classify the controller as DG1000 using the verified prefix rule."""
    validate_controller_sn(controller_sn)
    if controller_sn[:2] not in _CONTROLLER_PREFIXES or controller_sn[2:5] != _CONTROLLER_FAMILY:
        raise DeviceIdentityError(
            "controller SN does not identify a supported DG1000 controller",
            stage="identity",
        )
    return ControllerModel.DG1000


def ensure_recognized_arm_model(arm_model: ArmModel) -> ArmModel:
    """Refuse models outside the requirements' XF/XI/XS1305 scope."""
    if arm_model not in RECOGNIZED_ARM_MODELS:
        raise DeviceIdentityError(
            f"unsupported arm model: {arm_model!r}",
            stage="identity",
        )
    return arm_model


def validate_device_identity(device: DeviceInfo) -> DeviceInfo:
    """Apply all locally verified identity checks to a device snapshot."""
    validate_arm_sn(device.arm_sn)
    ensure_recognized_arm_model(device.arm_model)
    validate_controller_sn(device.controller_sn)
    if device.controller_model is not ControllerModel.DG1000:
        raise DeviceIdentityError(
            f"unsupported controller model: {device.controller_model!r}",
            stage="identity",
        )
    return device
