"""固件升级模块。

``FirmwareInstaller`` 执行安装并返回结构化 ``InstallReport``；
``FirmwareUpgrader`` 是编排层外观，只转交会话，不重启控制器。重启由编排层
在全部模块成功后统一执行一次。
"""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, UpgradeContext
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter
from xarm_upgrader.upgrades.base import BaseUpgrader
from xarm_upgrader.upgrades.firmware.installer import FirmwareInstaller

__all__ = ["FirmwareInstaller", "FirmwareUpgrader"]


class FirmwareUpgrader(BaseUpgrader):
    """安装 xArm 控制器固件包。"""

    item = UpgradeItemType.FIRMWARE

    def __init__(
        self,
        installer: FirmwareInstaller | None = None,
        *,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._installer = installer or FirmwareInstaller(reporter=reporter)

    def install(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package: Package,
    ) -> InstallReport:
        """上传并安装固件；不重启控制器。

        安装器已保证 ``axis`` / ``device_type`` 来自设备实时读取、每步检查
        退出码、失败记录 ``failure_step``。这里不再重复判断，只转交。
        """
        return self._installer.install(device, context, package)
