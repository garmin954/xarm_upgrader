"""四个驱动升级器的接线与板号映射测试。

不执行任何真实烧写：``ControllerFlashTool`` 被替换成记录调用的替身。
烧写判据（``ALL_SUCCEED_FLAG``）与失败隔离已有独立测试（``test_flash_tool.py``）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.base import BaseUpgrader
from xarm_upgrader.upgrades.drivers.flash_tool import (
    BoardFlashResult,
    BoardRequest,
    FlagState,
    FlashSession,
)
from xarm_upgrader.upgrades.drivers.upgrader_base import BOARD_OUTPUT_TAIL_LINES
from xarm_upgrader.upgrades.drivers.upgraders import (
    EndIOUpgrader,
    PwrUpgrader,
    SafeUpgrader,
    ServoUpgrader,
)
from xarm_upgrader.upgrades.registry import create_upgraders


class _NeverCancelled:
    @property
    def is_cancelled(self) -> bool:
        return False

    def raise_if_cancelled(self, stage: str) -> None:
        del stage


def _device(*, axis_count: int = 7) -> DeviceInfo:
    return DeviceInfo(
        ip="192.168.1.76",
        arm_sn="XS130512345678",
        arm_model=ArmModel.XS1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=Architecture.AARCH64,
        axis_count=axis_count,
        device_type=7,
    )


def _context(tmp_path: Path, *, axis_count: int = 7) -> UpgradeContext:
    return UpgradeContext(
        device=_device(axis_count=axis_count),
        versions=DeviceVersions(
            servo=tuple(
                AxisVersion(axis=axis, version=Version.parse("5.0.14"))
                for axis in range(1, axis_count + 1)
            ),
            end_io=Version.parse("3.1.6"),
            safe=Version.parse("5.6.14"),
            pwr=Version.parse("5.6.10"),
        ),
        target_version=Version.parse("5.0.19"),
        package_root=tmp_path / "packages",
        flash_tool_dir=tmp_path / "tools",
        command_timeout_s=60,
        transfer_timeout_s=60,
        driver_retry=0,
        cancellation=_NeverCancelled(),
    )


def _package(item: UpgradeItemType, tmp_path: Path, version: str = "5.0.19") -> Package:
    path = tmp_path / f"{item.value}.bin"
    path.write_bytes(b"board-binary")
    return Package(
        item=item,
        version=Version.parse(version),
        path=path,
        sha256="0" * 64,
        size_bytes=path.stat().st_size,
    )


class RecordingFlashTool:
    """记录 ``flash()`` 的调用参数并返回预置结果。"""

    def __init__(
        self,
        *,
        succeeded: bool = True,
        output_tail: tuple[str, ...] = (),
    ) -> None:
        self.succeeded = succeeded
        self.output_tail = output_tail
        self.calls: list[dict[str, Any]] = []

    def flash(
        self,
        device: Any,
        context: Any,
        boards: list[BoardRequest],
        *,
        io_version: Any = None,
    ) -> FlashSession:
        self.calls.append(
            {"device": device, "context": context, "boards": boards, "io_version": io_version}
        )
        results = tuple(
            BoardFlashResult(
                board_id=board.board_id,
                item=board.item,
                succeeded=self.succeeded,
                exit_status=0,
                flag=FlagState.TRUE if self.succeeded else FlagState.FALSE,
                failure_step=None if self.succeeded else "flash",
                reason=None if self.succeeded else "ALL_SUCCEED_FLAG:F reported",
                output_tail=self.output_tail,
            )
            for board in boards
        )
        return FlashSession(
            boards=results,
            failure_step=None if self.succeeded else "flash",
            reason=None if self.succeeded else "ALL_SUCCEED_FLAG:F reported",
        )


# ---------------------------------------------------------------------------
# 接线
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("upgrader_type", "item"),
    [
        (ServoUpgrader, UpgradeItemType.SERVO),
        (EndIOUpgrader, UpgradeItemType.END_IO),
        (SafeUpgrader, UpgradeItemType.SAFE),
        (PwrUpgrader, UpgradeItemType.PWR),
    ],
)
def test_driver_upgraders_are_base_upgraders(
    upgrader_type: type[BaseUpgrader],
    item: UpgradeItemType,
) -> None:
    assert issubclass(upgrader_type, BaseUpgrader)
    assert upgrader_type.item is item


def test_registry_returns_all_four_driver_upgraders_wired() -> None:
    by_item = {upgrader.item: upgrader for upgrader in create_upgraders()}
    assert isinstance(by_item[UpgradeItemType.SERVO], ServoUpgrader)
    assert isinstance(by_item[UpgradeItemType.END_IO], EndIOUpgrader)
    assert isinstance(by_item[UpgradeItemType.SAFE], SafeUpgrader)
    assert isinstance(by_item[UpgradeItemType.PWR], PwrUpgrader)


def test_report_carries_board_output_tail(tmp_path: Path) -> None:
    """驱动板的 flash.py 输出尾部要进入 InstallReport，供日志和结果使用。"""
    tool = RecordingFlashTool(output_tail=("ALL_SUCCEED_FLAG:T",))

    report = PwrUpgrader(flash_tool=tool).install(
        object(), _context(tmp_path), _package(UpgradeItemType.PWR, tmp_path)
    )

    assert report.output_tail == ("board 11: ALL_SUCCEED_FLAG:T",)


def test_report_keeps_ten_output_lines_per_board(tmp_path: Path) -> None:
    """多关节输出尾部按每块板 10 行保留，不能只剩最后一块板的日志。"""
    lines = tuple(f"line {index}" for index in range(1, 13))
    tool = RecordingFlashTool(output_tail=lines)

    report = ServoUpgrader(flash_tool=tool).install(
        object(),
        _context(tmp_path, axis_count=2),
        _package(UpgradeItemType.SERVO, tmp_path),
    )

    expected = tuple(
        f"board {board}: line {index}" for board in (1, 2) for index in range(3, 13)
    )
    assert BOARD_OUTPUT_TAIL_LINES == 10
    assert report.output_tail == expected


def test_every_registered_upgrader_is_a_concrete_implementation() -> None:
    """六个模块都已接线：注册表里必须是具体升级器。"""
    expected = {
        UpgradeItemType.FIRMWARE: "FirmwareUpgrader",
        UpgradeItemType.STUDIO: "StudioUpgrader",
        UpgradeItemType.SERVO: "ServoUpgrader",
        UpgradeItemType.END_IO: "EndIOUpgrader",
        UpgradeItemType.SAFE: "SafeUpgrader",
        UpgradeItemType.PWR: "PwrUpgrader",
    }

    for upgrader in create_upgraders():
        assert type(upgrader).__name__ == expected[upgrader.item]


# ---------------------------------------------------------------------------
# 板号映射
# ---------------------------------------------------------------------------


def test_servo_flashes_every_axis_in_order(tmp_path: Path) -> None:
    tool = RecordingFlashTool()
    ServoUpgrader(flash_tool=tool).install(
        object(), _context(tmp_path), _package(UpgradeItemType.SERVO, tmp_path)
    )

    boards = tool.calls[0]["boards"]
    assert [board.board_id for board in boards] == [1, 2, 3, 4, 5, 6, 7]
    assert all(board.item is UpgradeItemType.SERVO for board in boards)


def test_servo_uses_the_live_axis_count(tmp_path: Path) -> None:
    tool = RecordingFlashTool()
    ServoUpgrader(flash_tool=tool).install(
        object(),
        _context(tmp_path, axis_count=5),
        _package(UpgradeItemType.SERVO, tmp_path),
    )

    assert [board.board_id for board in tool.calls[0]["boards"]] == [1, 2, 3, 4, 5]


def test_servo_rejects_a_non_positive_axis_count(tmp_path: Path) -> None:
    context = _context(tmp_path)
    object.__setattr__(context, "device", _device(axis_count=0))
    with pytest.raises(ValueError):
        ServoUpgrader(flash_tool=RecordingFlashTool()).install(
            object(), context, _package(UpgradeItemType.SERVO, tmp_path)
        )


@pytest.mark.parametrize(
    ("upgrader_type", "item", "board_id"),
    [
        (EndIOUpgrader, UpgradeItemType.END_IO, 9),
        (SafeUpgrader, UpgradeItemType.SAFE, 10),
        (PwrUpgrader, UpgradeItemType.PWR, 11),
    ],
)
def test_single_board_upgraders_flash_one_board(
    upgrader_type: type[BaseUpgrader],
    item: UpgradeItemType,
    board_id: int,
    tmp_path: Path,
) -> None:
    tool = RecordingFlashTool()
    upgrader_type(flash_tool=tool).install(object(), _context(tmp_path), _package(item, tmp_path))

    boards = tool.calls[0]["boards"]
    assert [board.board_id for board in boards] == [board_id]
    assert boards[0].item is item


def test_end_io_passes_the_current_version_for_boot_id(tmp_path: Path) -> None:
    """9 号板需要当前 End IO 版本判定 Boot ID（1.x → 1，2.x/3.x → 9）。"""
    tool = RecordingFlashTool()
    EndIOUpgrader(flash_tool=tool).install(
        object(), _context(tmp_path), _package(UpgradeItemType.END_IO, tmp_path, "3.1.7")
    )

    assert tool.calls[0]["io_version"] == Version.parse("3.1.6")


@pytest.mark.parametrize("upgrader_type", [SafeUpgrader, PwrUpgrader, ServoUpgrader])
def test_non_end_io_upgraders_do_not_pass_an_io_version(
    upgrader_type: type[BaseUpgrader],
    tmp_path: Path,
) -> None:
    tool = RecordingFlashTool()
    upgrader_type(flash_tool=tool).install(
        object(),
        _context(tmp_path),
        _package(upgrader_type.item, tmp_path),
    )
    assert tool.calls[0]["io_version"] is None


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------


def test_successful_flash_reports_reboot_verification(tmp_path: Path) -> None:
    report = ServoUpgrader(flash_tool=RecordingFlashTool()).install(
        object(), _context(tmp_path), _package(UpgradeItemType.SERVO, tmp_path)
    )

    assert report.item is UpgradeItemType.SERVO
    assert report.failure_step is None
    assert report.error_code is None
    assert report.requires_reboot_verification is True
    assert any("confirmed only after the controller reboots" in w for w in report.warnings)


def test_failed_flash_reports_board_and_manual_inspection(tmp_path: Path) -> None:
    report = SafeUpgrader(flash_tool=RecordingFlashTool(succeeded=False)).install(
        object(), _context(tmp_path), _package(UpgradeItemType.SAFE, tmp_path)
    )

    assert report.failure_step == "flash"
    assert report.error_code is not None
    assert report.requires_reboot_verification is False
    assert "manual inspection" in (report.reason or "")
    assert "attempts=1" in (report.reason or "")
    assert any(step.name == "flash_board_10" and not step.succeeded for step in report.steps)


def test_report_records_the_version_before_install(tmp_path: Path) -> None:
    """安装前版本来自计划阶段读取的 ``context.versions``，不额外读一次设备。"""
    report = SafeUpgrader(flash_tool=RecordingFlashTool()).install(
        object(), _context(tmp_path), _package(UpgradeItemType.SAFE, tmp_path)
    )
    assert report.version_before == Version.parse("5.6.14")


def test_servo_report_does_not_fake_a_single_current_version(tmp_path: Path) -> None:
    """Servo 是多轴模块；逐轴值在计划里，报告不编造一个"当前版本"。"""
    report = ServoUpgrader(flash_tool=RecordingFlashTool()).install(
        object(), _context(tmp_path), _package(UpgradeItemType.SERVO, tmp_path)
    )
    assert report.version_before is None


def test_report_step_message_includes_attempts(tmp_path: Path) -> None:
    """安装报告步骤文本必须带尝试次数，供失败日志与审计核对。"""
    report = SafeUpgrader(flash_tool=RecordingFlashTool(succeeded=False)).install(
        object(), _context(tmp_path), _package(UpgradeItemType.SAFE, tmp_path)
    )

    step = next(step for step in report.steps if step.name == "flash_board_10")
    assert "attempts=1" in (step.message or "")


def test_report_records_every_board_step(tmp_path: Path) -> None:
    report = ServoUpgrader(flash_tool=RecordingFlashTool()).install(
        object(), _context(tmp_path), _package(UpgradeItemType.SERVO, tmp_path)
    )
    flashed = [step.name for step in report.steps if step.name.startswith("flash_board_")]
    assert flashed == [f"flash_board_{axis}" for axis in range(1, 8)]


def test_each_module_gets_its_own_flash_session(tmp_path: Path) -> None:
    """按模块分开调用：失败边界与报告边界一致，且不会在一次驱动切换后连烧四类板。"""
    tool = RecordingFlashTool()
    for upgrader_type, item in (
        (ServoUpgrader, UpgradeItemType.SERVO),
        (EndIOUpgrader, UpgradeItemType.END_IO),
        (SafeUpgrader, UpgradeItemType.SAFE),
        (PwrUpgrader, UpgradeItemType.PWR),
    ):
        upgrader_type(flash_tool=tool).install(
            object(), _context(tmp_path), _package(item, tmp_path)
        )

    assert len(tool.calls) == 4
    for call in tool.calls:
        items = {board.item for board in call["boards"]}
        assert len(items) == 1, "一次 flash 会话只能包含一个模块的板卡"
