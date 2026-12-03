"""Servo driver placeholder; axes must be flashed one at a time."""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.upgrades.base import NotPortedUpgrader


class ServoUpgrader(NotPortedUpgrader):
    """Installs servo firmware serially across the live axis count."""

    item = UpgradeItemType.SERVO
