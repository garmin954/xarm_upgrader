"""旧内部路径兼容：结果模型已统一归属到 ``xarm_upgrader.results``。"""

from __future__ import annotations

from xarm_upgrader.results import BatchResult, DeviceUpgradeResult, ModuleResult

__all__ = ["BatchResult", "DeviceUpgradeResult", "ModuleResult"]
