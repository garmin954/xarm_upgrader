"""Power board driver placeholder."""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.upgrades.base import NotPortedUpgrader


class PwrUpgrader(NotPortedUpgrader):
    """Installs power control board firmware."""

    item = UpgradeItemType.PWR
