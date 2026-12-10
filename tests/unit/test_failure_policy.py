"""``device_state_for_failure`` 的阶段映射测试。

这里锁定的是应用层唯一的“中止 → 设备状态”规则：取消永远为 ``STOPPED``；
写设备之前的条件不满足为 ``BLOCKED``；写阶段错误为 ``FAILED``。
"""

from __future__ import annotations

import pytest

from xarm_upgrader.application.failure_policy import FailurePhase, device_state_for_failure
from xarm_upgrader.domain.enums.states import DeviceState
from xarm_upgrader.domain.exceptions import (
    ConfigurationError,
    DeviceBusyError,
    UpgradeAbort,
    UpgradeCancelled,
    UpgradeError,
)
from xarm_upgrader.domain.exceptions import (
    ConnectionError as DeviceConnectionError,
)


@pytest.mark.parametrize("phase", list(FailurePhase))
def test_cancellation_is_stopped_in_every_phase(phase: FailurePhase) -> None:
    """取消不是设备失败；任何阶段都不能记成 FAILED。"""
    error = UpgradeCancelled("operator pressed Ctrl+C", stage="safe")

    assert device_state_for_failure(error, phase) is DeviceState.STOPPED


@pytest.mark.parametrize("phase", [FailurePhase.DEVICE_SETUP, FailurePhase.PREFLIGHT])
def test_connection_failure_before_any_write_is_failed(phase: FailurePhase) -> None:
    error = DeviceConnectionError("unreachable", stage="ssh")

    assert device_state_for_failure(error, phase) is DeviceState.FAILED


@pytest.mark.parametrize("phase", [FailurePhase.DEVICE_SETUP, FailurePhase.PREFLIGHT])
def test_precondition_failure_before_any_write_is_blocked(phase: FailurePhase) -> None:
    """身份/版本/包/架构不满足升级条件：设备本身没问题，记 BLOCKED。"""
    error = ConfigurationError("target version is missing", stage="config")

    assert device_state_for_failure(error, phase) is DeviceState.BLOCKED


def test_busy_lock_is_blocked() -> None:
    error = DeviceBusyError("another upgrader holds the lock", stage="lock")

    assert device_state_for_failure(error, FailurePhase.LOCK) is DeviceState.BLOCKED


@pytest.mark.parametrize(
    "phase",
    [FailurePhase.LOCK, FailurePhase.MODULES, FailurePhase.REBOOT, FailurePhase.VERIFICATION],
)
def test_errors_after_writes_start_are_failed(phase: FailurePhase) -> None:
    error = UpgradeError("install failed", stage="flash")

    assert device_state_for_failure(error, phase) is DeviceState.FAILED


def test_cancellation_is_not_a_failure_subclass() -> None:
    """捕获顺序不再重要：``except UpgradeError`` 不可能吞掉取消。"""
    error = UpgradeCancelled("stop", stage="lock")

    assert isinstance(error, UpgradeAbort)
    assert not isinstance(error, UpgradeError)
