"""End IO（末端板）驱动升级器。"""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.upgrade import UpgradeContext
from xarm_upgrader.upgrades.drivers.upgrader_base import DriverUpgrader

#: 末端板板号。
END_IO_BOARD_ID = 9

__all__ = ["END_IO_BOARD_ID", "EndIOUpgrader"]


class EndIOUpgrader(DriverUpgrader):
    """安装末端板固件。

    只有 9 号板需要把当前 End IO 版本传给 ``flash.py``，用于判定 Boot ID
    （1.x → 1，2.x/3.x → 9）。版本不可解析时 ``ControllerFlashTool`` 会拒绝
    烧写，而不是填一个默认值去猜。
    """

    item = UpgradeItemType.END_IO

    def board_ids(self, context: UpgradeContext) -> tuple[int, ...]:
        del context
        return (END_IO_BOARD_ID,)

    def io_version(self, context: UpgradeContext) -> object | None:
        """返回计划阶段读到的当前 End IO 版本。"""
        return context.versions.end_io
