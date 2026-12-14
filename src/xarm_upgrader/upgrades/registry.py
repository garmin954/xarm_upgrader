"""按固定安全顺序构建升级器注册表。"""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.policies.ordering import UPGRADE_ORDER
from xarm_upgrader.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter
from xarm_upgrader.upgrades.base import BaseUpgrader
from xarm_upgrader.upgrades.drivers.flash_tool import ControllerFlashTool
from xarm_upgrader.upgrades.drivers.upgraders import (
    EndIOUpgrader,
    PwrUpgrader,
    SafeUpgrader,
    ServoUpgrader,
)
from xarm_upgrader.upgrades.firmware import FirmwareUpgrader
from xarm_upgrader.upgrades.studio import StudioUpgrader


def create_upgraders(
    reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
) -> tuple[BaseUpgrader, ...]:
    """按不可变的固定顺序创建全部升级器。

    ``reporter`` 由组合根注入，安装器与烧写工具共用同一实例。
    """
    flash_tool = ControllerFlashTool(reporter=reporter)
    by_item: dict[UpgradeItemType, BaseUpgrader] = {
        UpgradeItemType.FIRMWARE: FirmwareUpgrader(reporter=reporter),
        UpgradeItemType.STUDIO: StudioUpgrader(reporter=reporter),
        UpgradeItemType.SERVO: ServoUpgrader(flash_tool=flash_tool),
        UpgradeItemType.END_IO: EndIOUpgrader(flash_tool=flash_tool),
        UpgradeItemType.SAFE: SafeUpgrader(flash_tool=flash_tool),
        UpgradeItemType.PWR: PwrUpgrader(flash_tool=flash_tool),
    }
    return tuple(by_item[item] for item in UPGRADE_ORDER)
