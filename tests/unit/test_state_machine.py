"""State transition policy tests."""

from __future__ import annotations

from itertools import pairwise

import pytest

from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import StateTransitionError
from xarm_upgrader.domain.policies.states import (
    ensure_device_transition,
    ensure_module_transition,
)


def test_documented_device_happy_path() -> None:
    path = (
        DeviceState.PENDING,
        DeviceState.PREFLIGHT,
        DeviceState.READY,
        DeviceState.UPGRADING,
        DeviceState.REBOOTING,
        DeviceState.VERIFYING,
        DeviceState.SUCCESS,
    )
    for current, new in pairwise(path):
        ensure_device_transition(current, new)


def test_no_upgrade_path() -> None:
    ensure_device_transition(DeviceState.PENDING, DeviceState.PREFLIGHT)
    ensure_device_transition(DeviceState.PREFLIGHT, DeviceState.READY)
    ensure_device_transition(DeviceState.READY, DeviceState.NO_UPGRADE_REQUIRED)


def test_module_happy_path_and_skip() -> None:
    path = (
        ModuleState.PENDING,
        ModuleState.CHECKING,
        ModuleState.READY,
        ModuleState.INSTALLING,
        ModuleState.INSTALLED,
        ModuleState.VERIFY_PENDING,
        ModuleState.VERIFIED,
    )
    for current, new in pairwise(path):
        ensure_module_transition(current, new)
    ensure_module_transition(ModuleState.CHECKING, ModuleState.SKIPPED)


def test_illegal_transitions_raise() -> None:
    with pytest.raises(StateTransitionError):
        ensure_device_transition(DeviceState.PENDING, DeviceState.SUCCESS)
    with pytest.raises(StateTransitionError):
        ensure_device_transition(DeviceState.READY, DeviceState.FAILED)
    with pytest.raises(StateTransitionError):
        ensure_module_transition(ModuleState.PENDING, ModuleState.INSTALLING)
    with pytest.raises(StateTransitionError):
        ensure_module_transition(ModuleState.VERIFIED, ModuleState.INSTALLING)


def test_terminal_states_have_no_outgoing_transitions() -> None:
    for state in (
        DeviceState.SUCCESS,
        DeviceState.NO_UPGRADE_REQUIRED,
        DeviceState.FAILED,
        DeviceState.STOPPED,
        DeviceState.BLOCKED,
    ):
        with pytest.raises(StateTransitionError):
            ensure_device_transition(state, DeviceState.PENDING)
