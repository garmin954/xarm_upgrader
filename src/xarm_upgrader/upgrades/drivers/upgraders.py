"""四个驱动板升级器：Servo / End IO / Safe / PWR。

它们只在两处不同：板号集合，以及末端板需要把当前 End IO 版本传给
``flash.py``。共同流程（上传工具、逐板烧写、报告转换）在 ``DriverUpgrader``，
这里只保留每个模块的差异声明，避免四个目录各自维护一份同样的代码。
"""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.upgrade import UpgradeContext
from xarm_upgrader.upgrades.drivers.board import (
    END_IO_BOARD_ID,
    PWR_BOARD_ID,
    SAFE_BOARD_ID,
    servo_board_ids,
)
from xarm_upgrader.upgrades.drivers.upgrader_base import DriverUpgrader

__all__ = ["EndIOUpgrader", "PwrUpgrader", "SafeUpgrader", "ServoUpgrader"]


class ServoUpgrader(DriverUpgrader):
    """安装关节驱动固件。

    板号 1..``axis_count``，顺序即执行顺序。``ControllerFlashTool`` 逐板调用
    一次 ``flash.py``，每次只传一个板号，因此同一时间只有一个轴在烧写
    （AGENTS.md 规则 6）。任一轴失败立即停止，不继续后续轴。
    """

    item = UpgradeItemType.SERVO

    def board_ids(self, context: UpgradeContext) -> tuple[int, ...]:
        """按设备实时轴数展开；不从配置或机型推断。"""
        return servo_board_ids(context.device.axis_count)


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


class SafeUpgrader(DriverUpgrader):
    """安装安全板固件。"""

    item = UpgradeItemType.SAFE

    def board_ids(self, context: UpgradeContext) -> tuple[int, ...]:
        del context
        return (SAFE_BOARD_ID,)


class PwrUpgrader(DriverUpgrader):
    """安装电源板固件。"""

    item = UpgradeItemType.PWR

    def board_ids(self, context: UpgradeContext) -> tuple[int, ...]:
        del context
        return (PWR_BOARD_ID,)
