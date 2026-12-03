"""Driver board upgraders."""

from xarm_upgrader.upgrades.drivers.end_io import EndIOUpgrader
from xarm_upgrader.upgrades.drivers.flash_tool import ControllerFlashTool
from xarm_upgrader.upgrades.drivers.pwr import PwrUpgrader
from xarm_upgrader.upgrades.drivers.safe import SafeUpgrader
from xarm_upgrader.upgrades.drivers.servo import ServoUpgrader

__all__ = [
    "ControllerFlashTool",
    "EndIOUpgrader",
    "PwrUpgrader",
    "SafeUpgrader",
    "ServoUpgrader",
]
