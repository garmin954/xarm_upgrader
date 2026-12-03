"""End IO driver placeholder."""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.upgrades.base import NotPortedUpgrader


class EndIOUpgrader(NotPortedUpgrader):
    """Installs end IO board firmware."""

    item = UpgradeItemType.END_IO
