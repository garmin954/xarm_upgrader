"""设备级与模块级升级状态。"""

from __future__ import annotations

from enum import Enum


class DeviceState(str, Enum):
    """单台控制器迁移的生命周期。"""

    PENDING = "PENDING"
    PREFLIGHT = "PREFLIGHT"
    BLOCKED = "BLOCKED"
    READY = "READY"
    UPGRADING = "UPGRADING"
    REBOOTING = "REBOOTING"
    VERIFYING = "VERIFYING"
    SUCCESS = "SUCCESS"
    NO_UPGRADE_REQUIRED = "NO_UPGRADE_REQUIRED"
    FAILED = "FAILED"
    STOPPED = "STOPPED"


class ModuleState(str, Enum):
    """设备计划中单个模块的生命周期。"""

    PENDING = "PENDING"
    CHECKING = "CHECKING"
    READY = "READY"
    INSTALLING = "INSTALLING"
    INSTALLED = "INSTALLED"
    VERIFY_PENDING = "VERIFY_PENDING"
    VERIFIED = "VERIFIED"
    SKIPPED = "SKIPPED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    STOPPED = "STOPPED"
