"""包的公开导出。

作为 SDK 导入时不得修改解释器全局设置；禁止写字节码只放在
``upgrade.py`` / ``python -m xarm_upgrader`` 入口。
"""

from xarm_upgrader._version import __version__
from xarm_upgrader.api import (
    get_config_items,
    get_current_versions,
    get_target_versions,
    reboot_controllers,
    run_upgrade,
    set_config_item,
    set_config_items,
    unlock_controllers,
)

__all__ = [
    "__version__",
    "get_config_items",
    "get_current_versions",
    "get_target_versions",
    "reboot_controllers",
    "run_upgrade",
    "set_config_item",
    "set_config_items",
    "unlock_controllers",
]
