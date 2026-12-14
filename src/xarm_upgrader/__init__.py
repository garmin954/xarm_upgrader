"""包的公开导出。

作为 SDK 导入时不得修改解释器全局设置；禁止写字节码只放在
``upgrade.py`` / ``python -m xarm_upgrader`` 入口。
"""

from xarm_upgrader._version import __version__
from xarm_upgrader.api import reboot_controllers, run_upgrade, unlock_controllers

__all__ = ["__version__", "reboot_controllers", "run_upgrade", "unlock_controllers"]
