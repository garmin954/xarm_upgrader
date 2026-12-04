"""Servo 驱动升级器：逐轴烧写，同一时间只允许一个轴。"""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.upgrade import UpgradeContext
from xarm_upgrader.upgrades.drivers.upgrader_base import DriverUpgrader

__all__ = ["ServoUpgrader"]


class ServoUpgrader(DriverUpgrader):
    """安装关节驱动固件。

    板号 1..``axis_count``，顺序即执行顺序。``ControllerFlashTool`` 逐板调用
    一次 ``flash.py``，每次只传一个板号，因此同一时间只有一个轴在烧写
    （AGENTS.md 规则 6）。任一轴失败立即停止，不继续后续轴。
    """

    item = UpgradeItemType.SERVO

    def board_ids(self, context: UpgradeContext) -> tuple[int, ...]:
        """按设备实时轴数展开；不从配置或机型推断。"""
        axis_count = context.device.axis_count
        if axis_count <= 0:
            raise ValueError(f"axis_count must be positive, got {axis_count}")
        return tuple(range(1, axis_count + 1))
