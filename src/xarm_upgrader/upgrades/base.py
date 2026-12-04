"""Unified upgrader interface and explicit placeholders.

接口演进（Phase 3）：

最初 `install(context, package)` **不接收设备会话**，因为当时还没有任何
连接实现。Phase 2.5 补上真实会话后，这个签名成了硬伤：升级器无法执行任何
远端操作，只能由编排层绕过接口直接调用 `XxxInstaller`——"所有升级模块实现
统一接口"（ARCHITECTURE.md §6）就名存实亡了。

现在 `install(device, context, package)` 接收会话；安装器与升级器的职责仍然
分开：

* **Installer** 只做这一个模块的远端步骤，不重启、不重试、不写最终结果；
* **Upgrader** 是编排层看到的外观（facade），负责把会话转交给安装器，
  并在这一层保证"不重启控制器"。

`read_current_version()` 与 `resolve_package()` 已从接口移除：计划阶段由
`PreflightService.build_plan()` 统一读取版本和解析包（见 Phase 2），让每个
升级器各自再读一遍只会产生两个版本来源。保留它们等于保留一条绕开计划的
隐路径。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import UpgradeNotImplementedError
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, InstallStep, UpgradeContext
from xarm_upgrader.domain.ports import DeviceSession


class BaseUpgrader(ABC):
    """One module's install behavior.

    Upgraders do not run the batch loop, reboot the controller, or produce the
    final batch summary. Version reading and package resolution belong to the
    plan (`PreflightService.build_plan`), not to individual upgraders.
    """

    item: ClassVar[UpgradeItemType]

    @abstractmethod
    def install(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package: Package,
    ) -> InstallReport:
        """Install one module. Must not reboot the whole controller."""

    def cleanup_after_verification(
        self,
        device: DeviceSession,
        context: UpgradeContext,
    ) -> tuple[InstallStep, ...]:
        """重启复检通过后的模块专属清理；默认无操作。

        只有确实需要保留回滚点、又必须在复检成功后释放的模块才覆盖它
        （目前只有 Studio 的 ``software-bak``）。清理失败不应把已经复检
        通过的设备判为失败，调用方记录为警告。
        """
        del device, context
        return ()


class NotPortedUpgrader(BaseUpgrader):
    """Explicit placeholder for modules not yet wired.

    It raises a typed error instead of attempting guessed device behavior, so a
    module that is not implemented can never look like it succeeded.
    """

    def _pending(self, operation: str) -> UpgradeNotImplementedError:
        return UpgradeNotImplementedError(
            f"{self.item.value} {operation} is not implemented yet",
            stage=self.item.value,
        )

    def install(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package: Package,
    ) -> InstallReport:
        del device, context, package
        raise self._pending("installation")


__all__ = ["BaseUpgrader", "NotPortedUpgrader"]
