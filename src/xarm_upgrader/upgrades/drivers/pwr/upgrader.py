"""PWR（电源板）驱动升级器。"""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.upgrade import UpgradeContext
from xarm_upgrader.upgrades.drivers.upgrader_base import DriverUpgrader

#: 电源板板号。
PWR_BOARD_ID = 11

__all__ = ["PWR_BOARD_ID", "PwrUpgrader"]


class PwrUpgrader(DriverUpgrader):
    """安装电源板固件。"""

    item = UpgradeItemType.PWR

    def board_ids(self, context: UpgradeContext) -> tuple[int, ...]:
        del context
        return (PWR_BOARD_ID,)
