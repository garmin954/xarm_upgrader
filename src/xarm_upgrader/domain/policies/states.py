"""State transition tables for device and module lifecycle.

Only transitions listed here are legal. Safety rules depend on stopping at a
failed module instead of trying implicit recovery transitions.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import StateTransitionError

_DEVICE_TRANSITIONS: Mapping[DeviceState, frozenset[DeviceState]] = MappingProxyType(
    {
        DeviceState.PENDING: frozenset(
            {DeviceState.PREFLIGHT, DeviceState.BLOCKED, DeviceState.STOPPED}
        ),
        DeviceState.PREFLIGHT: frozenset(
            {
                DeviceState.READY,
                DeviceState.BLOCKED,
                DeviceState.FAILED,
                DeviceState.STOPPED,
            }
        ),
        DeviceState.READY: frozenset(
            {
                DeviceState.UPGRADING,
                DeviceState.NO_UPGRADE_REQUIRED,
                DeviceState.STOPPED,
            }
        ),
        DeviceState.UPGRADING: frozenset(
            {DeviceState.REBOOTING, DeviceState.FAILED, DeviceState.STOPPED}
        ),
        DeviceState.REBOOTING: frozenset(
            {DeviceState.VERIFYING, DeviceState.FAILED, DeviceState.STOPPED}
        ),
        DeviceState.VERIFYING: frozenset({DeviceState.SUCCESS, DeviceState.FAILED}),
        DeviceState.BLOCKED: frozenset(),
        DeviceState.SUCCESS: frozenset(),
        DeviceState.NO_UPGRADE_REQUIRED: frozenset(),
        DeviceState.FAILED: frozenset(),
        DeviceState.STOPPED: frozenset(),
    }
)

_MODULE_TRANSITIONS: Mapping[ModuleState, frozenset[ModuleState]] = MappingProxyType(
    {
        ModuleState.PENDING: frozenset(
            {ModuleState.CHECKING, ModuleState.BLOCKED, ModuleState.STOPPED}
        ),
        ModuleState.CHECKING: frozenset(
            {
                ModuleState.READY,
                ModuleState.SKIPPED,
                ModuleState.BLOCKED,
                ModuleState.FAILED,
                ModuleState.STOPPED,
            }
        ),
        ModuleState.READY: frozenset({ModuleState.INSTALLING, ModuleState.STOPPED}),
        ModuleState.INSTALLING: frozenset(
            {ModuleState.INSTALLED, ModuleState.FAILED, ModuleState.STOPPED}
        ),
        ModuleState.INSTALLED: frozenset(
            {ModuleState.VERIFY_PENDING, ModuleState.VERIFIED, ModuleState.FAILED}
        ),
        ModuleState.VERIFY_PENDING: frozenset({ModuleState.VERIFIED, ModuleState.FAILED}),
        ModuleState.SKIPPED: frozenset(),
        ModuleState.VERIFIED: frozenset(),
        ModuleState.FAILED: frozenset(),
        ModuleState.BLOCKED: frozenset(),
        ModuleState.STOPPED: frozenset(),
    }
)


def ensure_device_transition(current: DeviceState, new: DeviceState) -> None:
    """Raise if a device transition is not explicitly allowed."""
    if new not in _DEVICE_TRANSITIONS[current]:
        raise StateTransitionError(
            f"illegal device transition {current.value} -> {new.value}",
            stage="state",
        )


def ensure_module_transition(current: ModuleState, new: ModuleState) -> None:
    """Raise if a module transition is not explicitly allowed."""
    if new not in _MODULE_TRANSITIONS[current]:
        raise StateTransitionError(
            f"illegal module transition {current.value} -> {new.value}",
            stage="state",
        )
