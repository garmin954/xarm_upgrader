"""版本比较决策。"""

from __future__ import annotations

from enum import Enum


class VersionDecision(str, Enum):
    """当前版本与配置目标版本比较的结果。"""

    SKIP = "SKIP"
    INSTALL = "INSTALL"
    BLOCK = "BLOCK"
