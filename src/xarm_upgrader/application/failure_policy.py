"""把一次预期中止映射成设备状态。

取消永远优先，任何阶段都映射为 ``STOPPED``；设备建立/预检阶段连接失败记
``FAILED``，其余记 ``BLOCKED``；加锁阶段 ``DeviceBusyError`` 记 ``BLOCKED``，
其余写阶段错误记 ``FAILED``；模块、重启、复检阶段记 ``FAILED``。调用方只需
给出阶段和异常，不必自行判断异常类型与捕获顺序。
"""

from __future__ import annotations

from enum import Enum

from xarm_upgrader.domain.enums.states import DeviceState
from xarm_upgrader.domain.exceptions import (
    ConnectionError as DeviceConnectionError,
)
from xarm_upgrader.domain.exceptions import (
    DeviceBusyError,
    UpgradeAbort,
    UpgradeCancelled,
)


class FailurePhase(str, Enum):
    """设备生命周期中发生中止的位置。"""

    DEVICE_SETUP = "device_setup"
    PREFLIGHT = "preflight"
    LOCK = "lock"
    MODULES = "modules"
    REBOOT = "reboot"
    VERIFICATION = "verification"


#: 尚未开始写设备的阶段：不满足条件时优先记为 ``BLOCKED``。
_BLOCKING_PHASES = frozenset({FailurePhase.DEVICE_SETUP, FailurePhase.PREFLIGHT})


def is_cancellation(error: UpgradeAbort) -> bool:
    """是否属于操作员取消（用于日志级别与批次停止判断）。"""
    return isinstance(error, UpgradeCancelled)


def device_state_for_failure(error: UpgradeAbort, phase: FailurePhase) -> DeviceState:
    """返回该阶段中止时应记录的设备状态。

    取消检查必须放在最前面：``UpgradeCancelled`` 不是设备失败，任何阶段
    都不能因为捕获顺序把它归入 ``FAILED``。
    """
    if is_cancellation(error):
        return DeviceState.STOPPED
    if phase in _BLOCKING_PHASES:
        if isinstance(error, DeviceConnectionError):
            return DeviceState.FAILED
        return DeviceState.BLOCKED
    if phase is FailurePhase.LOCK and isinstance(error, DeviceBusyError):
        return DeviceState.BLOCKED
    return DeviceState.FAILED


__all__ = ["FailurePhase", "device_state_for_failure", "is_cancellation"]
