"""Domain policies."""

from xarm_upgrader.domain.policies.identity import (
    RECOGNIZED_ARM_MODELS,
    controller_model_from_sn,
    ensure_recognized_arm_model,
    validate_arm_sn,
    validate_controller_sn,
    validate_device_identity,
)
from xarm_upgrader.domain.policies.ordering import UPGRADE_ORDER, canonical_order
from xarm_upgrader.domain.policies.states import (
    ensure_device_transition,
    ensure_module_transition,
)
from xarm_upgrader.domain.policies.version_policy import (
    VersionAssessment,
    assess_version,
)

__all__ = [
    "RECOGNIZED_ARM_MODELS",
    "UPGRADE_ORDER",
    "VersionAssessment",
    "assess_version",
    "canonical_order",
    "controller_model_from_sn",
    "ensure_device_transition",
    "ensure_module_transition",
    "ensure_recognized_arm_model",
    "validate_arm_sn",
    "validate_controller_sn",
    "validate_device_identity",
]
