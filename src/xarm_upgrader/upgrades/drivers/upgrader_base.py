"""驱动板升级器的共同部分。

四个驱动模块（Servo / End IO / Safe / PWR）的安装流程完全一致：

1. 把**本模块**的板号请求交给 ``ControllerFlashTool.flash()``；
2. 把 ``FlashSession`` 转成统一的 ``InstallReport``。

真正的差别只有两处：板号集合（Servo 是 1..N，其它各一块），以及
``io_version`` 只有末端板需要。

**为什么每个模块单独调用一次 ``flash()``**：`flash.py` 每次调用都会执行
kill → `rmmod amba-pl011` → `insmod` → 烧写。若把四个模块合并成一次会话，
所有板卡会在**同一次**驱动切换后连续烧写；一旦中途失败，现场停留在
"驱动已切换、服务已停止"的状态，且无法区分是哪一块板造成的。按模块分开
调用，失败边界与报告边界一致（``DRIVER_FLASH.md §8``：任一板失败立即停止）。

代价是每个模块都要重新上传/解压一次工具归档。这是有意的：把"工具准备"
与"烧写"绑定在同一个事务里，避免出现"工具是上一轮留下的旧版本"这种状态。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from xarm_upgrader.application.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, InstallStep, UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.infrastructure.ssh.output import collect_output_tail
from xarm_upgrader.upgrades.base import BaseUpgrader
from xarm_upgrader.upgrades.drivers.flash_tool import (
    BoardRequest,
    ControllerFlashTool,
    FlashSession,
)


class DriverUpgrader(BaseUpgrader):
    """一块驱动板的升级器；子类只需给出板号集合。"""

    def __init__(
        self,
        flash_tool: ControllerFlashTool | None = None,
        *,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._flash_tool = flash_tool or ControllerFlashTool(reporter=reporter)

    def board_ids(self, context: UpgradeContext) -> tuple[int, ...]:
        """本模块要烧写的板号，按执行顺序。"""
        raise NotImplementedError

    def io_version(self, context: UpgradeContext) -> object | None:
        """末端板需要当前 End IO 版本以判定 Boot ID；其它模块返回 ``None``。"""
        return None

    def install(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package: Package,
    ) -> InstallReport:
        started = datetime.now(timezone.utc)
        boards = [
            BoardRequest(board_id=board_id, package=package) for board_id in self.board_ids(context)
        ]

        session = self._flash_tool.flash(
            device,
            context,
            boards,
            io_version=self.io_version(context),
        )
        return _to_report(
            self.item,
            started,
            package,
            session,
            version_before=_version_before(self.item, context),
        )


def _to_report(
    item: UpgradeItemType,
    started: datetime,
    package: Package,
    session: FlashSession,
    *,
    version_before: Version | None,
) -> InstallReport:
    """把 ``FlashSession`` 转成统一的 ``InstallReport``。

    失败信息必须完整保留：板号、失败步骤、错误码、输出尾部。烧写失败后现场
    可能停在"驱动已切换、服务已停止"，操作员需要这些信息才能人工恢复。
    """
    finished = datetime.now(timezone.utc)
    prefixed = (
        f"board {board.board_id}: {line}" for board in session.boards for line in board.output_tail
    )
    output_tail = collect_output_tail(*prefixed)
    steps: list[InstallStep] = list(session.prepare_steps)
    for board in session.boards:
        steps.append(
            InstallStep(
                name=f"flash_board_{board.board_id}",
                exit_status=board.exit_status,
                succeeded=board.succeeded,
                message=board.reason or f"{board.flag.value}",
            )
        )

    if session.succeeded:
        warnings = (
            "driver version is confirmed only after the controller reboots; "
            "the controller is left with the flashing driver loaded until then",
        )
        return InstallReport(
            item=item,
            started_at=started,
            finished_at=finished,
            package_path=Path(package.path),
            package_sha256=package.sha256,
            steps=tuple(steps),
            version_before=version_before,
            requires_reboot_verification=True,
            warnings=warnings,
            output_tail=output_tail,
        )

    reason = session.reason or "driver flashing failed"
    if session.needs_manual_inspection():
        reason += (
            "; the controller may be left with the flashing serial driver loaded and the "
            "controller services stopped — manual inspection is required"
        )
    return InstallReport(
        item=item,
        started_at=started,
        finished_at=finished,
        package_path=Path(package.path),
        package_sha256=package.sha256,
        steps=tuple(steps),
        version_before=version_before,
        failure_step=session.failure_step or "flash",
        error_code=session.error_code or ErrorCode.FLASH_PROTOCOL_FAILED,
        reason=reason,
        warnings=(),
        output_tail=output_tail,
    )


def _version_before(item: UpgradeItemType, context: UpgradeContext) -> Version | None:
    """安装前版本来自计划阶段的读取，不额外读一次设备。

    Servo 是多轴模块，没有单一的"当前版本"；逐轴值在 ``UpgradeItem.axis_versions``
    里，报告不重复记录一份可能误导的单一值。
    """
    if item is UpgradeItemType.SERVO:
        return None
    return context.versions.single_item_version(item)


__all__ = ["DriverUpgrader"]
