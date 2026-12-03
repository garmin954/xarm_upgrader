"""Firmware module placeholder.

Verified source facts for Phase 1.5 porting live in docs/MODULES.md §2. No
installation logic is implemented here yet.
"""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.upgrades.base import NotPortedUpgrader


class FirmwareUpgrader(NotPortedUpgrader):
    """Installs the xArm controller firmware package."""

    item = UpgradeItemType.FIRMWARE
