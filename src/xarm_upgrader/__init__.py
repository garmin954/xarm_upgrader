"""Public package exports.

作为 SDK 被其它项目导入时，本包不得修改解释器全局设置。禁止写字节码的
逻辑只放在源码树入口 ``upgrade.py`` / ``python -m xarm_upgrader``，不放在
包初始化里。
"""

from xarm_upgrader._version import __version__
from xarm_upgrader.api import reboot_controllers, run_upgrade

__all__ = ["__version__", "reboot_controllers", "run_upgrade"]
