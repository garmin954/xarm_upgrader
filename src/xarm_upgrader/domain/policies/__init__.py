"""Domain policies."""

from xarm_upgrader.domain.policies.architecture import (
    UNAME_TO_ARCHITECTURE,
    ensure_supported_architecture,
    parse_uname_machine,
)
from xarm_upgrader.domain.policies.identity import (
    RECOGNIZED_ARM_MODELS,
    SUPPORTED_UPGRADE_ARM_MODELS,
    SUPPORTED_UPGRADE_CONTROLLER_MODEL,
    controller_model_from_sn,
    ensure_recognized_arm_model,
    ensure_upgrade_supported,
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
    "SUPPORTED_UPGRADE_ARM_MODELS",
    "SUPPORTED_UPGRADE_CONTROLLER_MODEL",
    "UNAME_TO_ARCHITECTURE",
    "UPGRADE_ORDER",
    "VersionAssessment",
    "assess_version",
    "canonical_order",
    "controller_model_from_sn",
    "ensure_device_transition",
    "ensure_module_transition",
    "ensure_recognized_arm_model",
    "ensure_supported_architecture",
    "ensure_upgrade_supported",
    "parse_uname_machine",
    "validate_arm_sn",
    "validate_controller_sn",
    "validate_device_identity",
]
