"""升级模块及其规范标识。"""

from __future__ import annotations

from enum import Enum


class UpgradeItemType(str, Enum):
    """六个可独立升级的模块。"""

    FIRMWARE = "firmware"
    STUDIO = "studio"
    SERVO = "servo"
    END_IO = "end_io"
    SAFE = "safe"
    PWR = "pwr"
