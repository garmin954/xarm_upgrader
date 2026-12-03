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

    @property
    def display_name(self) -> str:
        """Human-readable module name used in logs and reports."""
        return _DISPLAY_NAMES[self]


_DISPLAY_NAMES: dict[UpgradeItemType, str] = {
    UpgradeItemType.FIRMWARE: "Firmware",
    UpgradeItemType.STUDIO: "Studio",
    UpgradeItemType.SERVO: "Servo",
    UpgradeItemType.END_IO: "End IO",
    UpgradeItemType.SAFE: "Safe",
    UpgradeItemType.PWR: "PWR",
}
