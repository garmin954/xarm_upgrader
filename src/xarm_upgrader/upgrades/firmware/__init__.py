"""固件升级模块。

安装逻辑在 ``FirmwareInstaller`` 中实现并已单测覆盖；``FirmwareUpgrader``
是编排层看到的外观，负责把会话转交给安装器。

分层原因：``FirmwareInstaller`` 已经会返回结构化 ``InstallReport``，再在
升级器里包一层"检查结果"只会变成同义反复。升级器唯一额外承担的责任是
**不重启控制器**——重启由编排层在全部模块成功后统一执行一次。
"""

from __future__ import annotations

from xarm_upgrader.application.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, UpgradeContext
from xarm_upgrader.domain.ports import DeviceSession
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
