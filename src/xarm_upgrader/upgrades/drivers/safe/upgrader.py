"""Safe（安全板）驱动升级器。"""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.upgrade import UpgradeContext
from xarm_upgrader.upgrades.drivers.upgrader_base import DriverUpgrader

#: 安全板板号。
SAFE_BOARD_ID = 10

__all__ = ["SAFE_BOARD_ID", "SafeUpgrader"]


class SafeUpgrader(DriverUpgrader):
    """安装安全板固件。"""

    item = UpgradeItemType.SAFE

    def board_ids(self, context: UpgradeContext) -> tuple[int, ...]:
        del context
        return (SAFE_BOARD_ID,)
