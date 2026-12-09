"""Upgrade modules and their canonical identifiers."""

from __future__ import annotations

from enum import Enum


class UpgradeItemType(str, Enum):
    """The six independently upgradable modules."""

    FIRMWARE = "firmware"
    STUDIO = "studio"
    SERVO = "servo"
    END_IO = "end_io"
    SAFE = "safe"
    PWR = "pwr"
