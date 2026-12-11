"""驱动板升级器、板号身份与包选择规则。"""

from xarm_upgrader.upgrades.drivers.board import (
    BOARD_SPECS,
    END_IO_BOARD_ID,
    PWR_BOARD_ID,
    SAFE_BOARD_ID,
    SERVO_BOARD_IDS,
    BoardSpec,
    servo_board_ids,
)
from xarm_upgrader.upgrades.drivers.flash_tool import (
    BoardRequest,
    ControllerFlashTool,
    FlagState,
    FlashSession,
)
from xarm_upgrader.upgrades.drivers.package_rules import (
    DRIVER_BOARD_PREFIX,
    current_versions_for,
    driver_package_directory,
    find_unique_board_package,
    parse_board_version,
)
from xarm_upgrader.upgrades.drivers.upgraders import (
    EndIOUpgrader,
    PwrUpgrader,
    SafeUpgrader,
    ServoUpgrader,
)

__all__ = [
    "BOARD_SPECS",
    "DRIVER_BOARD_PREFIX",
    "END_IO_BOARD_ID",
    "PWR_BOARD_ID",
    "SAFE_BOARD_ID",
    "SERVO_BOARD_IDS",
    "BoardRequest",
    "BoardSpec",
    "ControllerFlashTool",
    "EndIOUpgrader",
    "FlagState",
    "FlashSession",
    "PwrUpgrader",
    "SafeUpgrader",
    "ServoUpgrader",
    "current_versions_for",
    "driver_package_directory",
    "find_unique_board_package",
    "parse_board_version",
    "servo_board_ids",
]
