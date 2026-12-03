"""固件升级模块。

安装逻辑在 ``FirmwareInstaller`` 中实现并已单测覆盖；本类保持
``BaseUpgrader`` 接口不变，设备会话由 Phase 2/5 的编排层注入。
"""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.upgrades.base import NotPortedUpgrader
from xarm_upgrader.upgrades.firmware.installer import FirmwareInstaller

__all__ = ["FirmwareInstaller", "FirmwareUpgrader"]


class FirmwareUpgrader(NotPortedUpgrader):
    """安装 xArm 控制器固件包。

    ``BaseUpgrader.install(context, package)`` 不接收设备会话，因此实际
    安装由编排层用 ``FirmwareInstaller.install(device, context, package)``
    调用；本类在 Phase 2/5 完成接线前保持显式未实现。
    """

    item = UpgradeItemType.FIRMWARE
