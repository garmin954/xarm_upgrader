"""Device-level and module-level upgrade states."""

from __future__ import annotations

from enum import Enum


class DeviceState(str, Enum):
    """Lifecycle of a single controller migration."""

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
    """Lifecycle of one module within a device plan."""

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
