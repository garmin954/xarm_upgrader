"""升级器统一接口。

安装器只执行单个模块的远端步骤，不重启、不重试、不写最终结果；升级器是
编排层看到的外观，把会话转交给安装器并保证不重启控制器。版本读取与包解析
属于计划阶段，不在接口内重复。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, InstallStep, UpgradeContext
from xarm_upgrader.domain.ports import DeviceSession


class BaseUpgrader(ABC):
    """单个模块的安装行为。

    不执行批次循环、不重启控制器、不生成批次汇总；版本读取与包解析属于
    计划阶段。
    """

    item: ClassVar[UpgradeItemType]

    @abstractmethod
    def install(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package: Package,
    ) -> InstallReport:
        """安装一个模块；不得重启整机控制器。"""

    def cleanup_after_verification(
        self,
        device: DeviceSession,
        context: UpgradeContext,
    ) -> tuple[InstallStep, ...]:
        """重启复检通过后的模块专属清理；默认无操作。

        只有 Studio 需要在此释放 ``software-bak``；清理失败只记警告，不把
        已复检通过的设备判为失败。
        """
        del device, context
        return ()


__all__ = ["BaseUpgrader"]
