"""驱动板升级器的共同部分。

四个驱动模块（Servo / End IO / Safe / PWR）都把本模块的板号请求交给
``ControllerFlashTool.flash()``，再把 ``FlashSession`` 转成 ``InstallReport``。
每个模块单独调用一次 ``flash()``：每次都会 kill 进程并切换串口驱动，失败
边界因此与报告边界一致，任一板失败立即停止。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, InstallStep, UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.infrastructure.ssh.output import collect_output_tail
from xarm_upgrader.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter
from xarm_upgrader.upgrades.base import BaseUpgrader
from xarm_upgrader.upgrades.drivers.flash_tool import (
    BoardRequest,
    ControllerFlashTool,
    FlashSession,
)

#: 每块驱动板在模块汇总的 ``output_tail`` 中保留的尾部行数。
BOARD_OUTPUT_TAIL_LINES = 10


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
    output_tail = _board_output_tail(session)
    steps: list[InstallStep] = list(session.prepare_steps)
    for board in session.boards:
        steps.append(
            InstallStep(
                name=f"flash_board_{board.board_id}",
                exit_status=board.exit_status,
                succeeded=board.succeeded,
                message=f"{board.flag.value}, attempts={board.attempts}"
                + (f": {board.reason}" if board.reason else ""),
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

    attempts = session.failed_board.attempts if session.failed_board is not None else 1
    reason = f"{session.reason or 'driver flashing failed'} (attempts={attempts})"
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


def _board_output_tail(session: FlashSession) -> tuple[str, ...]:
    """按板合并输出尾部：每块板保留最后 10 行，避免只留下最后一块板的日志。

    总上限是 ``BOARD_OUTPUT_TAIL_LINES × 板数``；仍统一经过
    ``collect_output_tail()`` 完成脱敏与单行长度截断。
    """
    if not session.boards:
        return ()
    prefixed = (
        f"board {board.board_id}: {line}"
        for board in session.boards
        for line in board.output_tail[-BOARD_OUTPUT_TAIL_LINES:]
    )
    limit = BOARD_OUTPUT_TAIL_LINES * len(session.boards)
    return collect_output_tail(*prefixed, limit=limit)


def _version_before(item: UpgradeItemType, context: UpgradeContext) -> Version | None:
    """安装前版本来自计划阶段的读取，不额外读一次设备。

    Servo 是多轴模块，没有单一的"当前版本"；逐轴值在 ``UpgradeItem.axis_versions``
    里，报告不重复记录一份可能误导的单一值。
    """
    if item is UpgradeItemType.SERVO:
        return None
    return context.versions.single_item_version(item)


__all__ = ["BOARD_OUTPUT_TAIL_LINES", "DriverUpgrader"]
