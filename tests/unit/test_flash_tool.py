"""控制器端烧写工具调用封装的单元测试。

全部使用假设备与假包；不连接任何设备，不执行真实烧写。
"""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from tests.support import RecordingProgressReporter
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import DeviceReadError, TransferError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.drivers.board import BOARD_SPECS
from xarm_upgrader.upgrades.drivers.flash_tool import (
    ALL_SUCCEED_MARKER,
    REMOTE_FLASH_SCRIPT,
    REMOTE_TOOL_DIR,
    BoardRequest,
    ControllerFlashTool,
    FlagState,
    parse_all_succeed_flag,
    parse_single_succeed_flags,
)

OK_OUTPUT = "[JointUpgrade] ALL_SUCCEED_FLAG:T"
FAIL_OUTPUT = "[JointUpgrade] ALL_SUCCEED_FLAG:F"


class FakeDevice:
    """记录上传与命令，可注入返回结果或传输失败。"""

    def __init__(self) -> None:
        self.uploads: list[tuple[Path, str]] = []
        self.commands: list[str] = []
        self.command_sudo: list[bool] = []
        self.fail_upload = False
        #: 轴 1..N 的使能状态；默认全部断使能（满足烧写前置条件）。
        self.motor_enable_states: tuple[bool | int, ...] = (False,) * 6
        self.fail_motor_enable_read = False
        self.motor_enable_reads = 0
        #: 命令片段 -> 返回结果；先匹配先返回。
        self.responses: list[tuple[str, RemoteCommandResult]] = []
        #: 按调用顺序消费的 ``flash.py`` 返回结果；用于模拟先失败后成功。
        self.flash_responses: list[RemoteCommandResult] = []

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        self.motor_enable_reads += 1
        if self.fail_motor_enable_read:
            raise DeviceReadError("motor enable states unavailable", stage="sdk")
        return tuple(bool(state) for state in self.motor_enable_states)

    def upload_file(self, local_path: Path, remote_path: str, *, timeout_s: float) -> None:
        del timeout_s
        if self.fail_upload:
            raise TransferError("upload failed", stage="transfer")
        self.uploads.append((Path(local_path), remote_path))

    def execute_command(
        self, command: str, *, timeout_s: float, sudo: bool = False
    ) -> RemoteCommandResult:
        del timeout_s
        self.commands.append(command)
        self.command_sudo.append(sudo)
        if command.startswith("python3 ") and self.flash_responses:
            return self.flash_responses.pop(0)
        for fragment, result in self.responses:
            if fragment in command:
                return result
        return RemoteCommandResult(0, stdout=OK_OUTPUT)


class FakeCancellation:
    @property
    def is_cancelled(self) -> bool:
        return False

    def raise_if_cancelled(self, stage: str) -> None:
        del stage


def _device_info(
    axis_count: int = 6,
    *,
    architecture: Architecture = Architecture.AARCH64,
) -> DeviceInfo:
    return DeviceInfo(
        ip="192.168.1.76",
        arm_sn="XI130504F56A13",
        arm_model=ArmModel.XI1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=architecture,
        axis_count=axis_count,
        device_type=6,
    )


def _context(tmp_path: Path, **overrides: object) -> UpgradeContext:
    values: dict[str, object] = {
        "device": _device_info(),
        "versions": DeviceVersions(end_io=Version.parse("3.1.7")),
        "target_version": Version.parse("3.1.7"),
        "package_root": tmp_path,
        "flash_tool_dir": tmp_path,
        "command_timeout_s": 60.0,
        "transfer_timeout_s": 120.0,
        "driver_retry": 0,
        "cancellation": FakeCancellation(),
    }
    values.update(overrides)
    return UpgradeContext(**values)  # type: ignore[arg-type]


def _archive(
    tmp_path: Path,
    members: tuple[str, ...] | None = None,
    *,
    architecture: Architecture = Architecture.AARCH64,
) -> Path:
    """构造最小的烧写工具归档；默认包含对应架构的必需成员。"""
    if architecture is Architecture.X86_64:
        default_members = (
            "joint_1300_flash_tool/flash.py",
            "joint_1300_flash_tool/joint_flash/joint_update2.py",
            "joint_1300_flash_tool/joint_flash/ymodem.py",
        )
        archive_name = "x86_tool.tar.gz"
    else:
        default_members = (
            "joint_lite6_flash_tool/flash.py",
            "joint_lite6_flash_tool/joint_flash/joint_update2.py",
            "joint_lite6_flash_tool/joint_flash/ymodem.py",
        )
        archive_name = "arm_tool.tar.gz"
    names = members or default_members
    path = tmp_path / archive_name
    with tarfile.open(path, "w:gz") as archive:
        for name in names:
            data = b"# rehearsal\n"
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


def _package(tmp_path: Path, name: str = "ServoGD32F425App_V5.0.19_debug_20261103.bin") -> Package:
    path = tmp_path / name
    path.write_bytes(b"fake-binary")
    return Package(item=UpgradeItemType.SERVO, version=Version.parse("5.0.19"), path=path)


def _board(board_id: int, tmp_path: Path) -> BoardRequest:
    return BoardRequest(board_id=board_id, package=_package(tmp_path))


def _tool(tmp_path: Path) -> ControllerFlashTool:
    _archive(tmp_path)
    return ControllerFlashTool()


def _x86_context(tmp_path: Path, **overrides: object) -> UpgradeContext:
    return _context(
        tmp_path,
        device=_device_info(architecture=Architecture.X86_64),
        **overrides,
    )


def test_happy_path_flashes_each_board_once(tmp_path: Path) -> None:
    device = FakeDevice()
    tool = _tool(tmp_path)
    boards = [_board(board_id, tmp_path) for board_id in (1, 2)]

    session = tool.flash(device, _context(tmp_path), boards)

    assert session.succeeded is True
    assert [board.board_id for board in session.boards] == [1, 2]
    flash_commands = [c for c in device.commands if c.startswith("python3 ")]
    assert len(flash_commands) == 2
    assert all(c.startswith("python3 ") for c in flash_commands)


def test_flash_command_matches_contract(tmp_path: Path) -> None:
    """命令必须是 ``flash.py <axis> <board> 0 600 [io]``。"""
    device = FakeDevice()
    tool = _tool(tmp_path)

    tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    command = next(c for c in device.commands if c.startswith("python3 "))
    assert command == f"python3 {REMOTE_TOOL_DIR}/flash.py 6 1 0 600"


def test_flash_never_retries_when_retry_is_zero(tmp_path: Path) -> None:
    """``common.retry=0``：失败板只调用一次。"""
    device = FakeDevice()
    device.responses.append(("python3 ", RemoteCommandResult(0, stdout=FAIL_OUTPUT)))
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is False
    assert session.boards[0].attempts == 1
    assert len([c for c in device.commands if c.startswith("python3 ")]) == 1


def test_driver_retry_reruns_flash_py_until_success(tmp_path: Path) -> None:
    """单板失败后重新执行整个 flash.py，成功即停止重试。"""
    device = FakeDevice()
    device.flash_responses = [
        RemoteCommandResult(0, stdout=FAIL_OUTPUT),
        RemoteCommandResult(0, stdout=FAIL_OUTPUT),
        RemoteCommandResult(0, stdout=OK_OUTPUT),
    ]
    tool = _tool(tmp_path)

    session = tool.flash(
        device,
        _context(tmp_path, driver_retry=2),
        [_board(1, tmp_path)],
    )

    assert session.succeeded is True
    assert session.boards[0].attempts == 3
    commands = [c for c in device.commands if c.startswith("python3 ")]
    assert len(commands) == 3
    assert len(set(commands)) == 1, "每次重试重新执行同一条 flash.py 命令"
    assert [remote for _, remote in device.uploads].count(
        f"{REMOTE_TOOL_DIR}/uf_servo_app.bin"
    ) == 1, "重试不重复上传 BIN"


def test_driver_retry_exhaustion_reports_attempts_and_stops(tmp_path: Path) -> None:
    """重试耗尽后仍失败：停止当前设备，结果与日志带尝试次数。"""
    reporter = RecordingProgressReporter()
    device = FakeDevice()
    device.flash_responses = [
        RemoteCommandResult(0, stdout=FAIL_OUTPUT),
        RemoteCommandResult(0, stdout=FAIL_OUTPUT),
    ]
    _archive(tmp_path)
    tool = ControllerFlashTool(reporter=reporter)

    session = tool.flash(
        device,
        _context(tmp_path, driver_retry=1),
        [_board(1, tmp_path), _board(2, tmp_path)],
    )

    assert session.succeeded is False
    assert [board.board_id for board in session.boards] == [1]
    assert session.boards[0].attempts == 2
    assert len([c for c in device.commands if c.startswith("python3 ")]) == 2
    assert any("attempt 1/2" in record.message for record in reporter.records)
    assert any("rerunning flash.py" in record.message for record in reporter.records)
    assert any(
        record.level == "warning" and "after 2 attempt(s)" in record.message
        for record in reporter.records
    )


def test_driver_retry_switches_to_hard_reboot_after_three_soft_attempts(
    tmp_path: Path,
) -> None:
    """沿用生产工具策略：前 3 次软重启参数 0，第 4 次起硬重启参数 1。"""
    device = FakeDevice()
    device.flash_responses = [
        RemoteCommandResult(0, stdout=FAIL_OUTPUT),
        RemoteCommandResult(0, stdout=FAIL_OUTPUT),
        RemoteCommandResult(0, stdout=FAIL_OUTPUT),
        RemoteCommandResult(0, stdout=OK_OUTPUT),
    ]
    tool = _tool(tmp_path)

    session = tool.flash(
        device,
        _context(tmp_path, driver_retry=3),
        [_board(1, tmp_path)],
    )

    assert session.succeeded is True
    assert session.boards[0].attempts == 4
    commands = [c for c in device.commands if c.startswith("python3 ")]
    assert commands == [
        f"python3 {REMOTE_FLASH_SCRIPT} 6 1 0 600",
        f"python3 {REMOTE_FLASH_SCRIPT} 6 1 0 600",
        f"python3 {REMOTE_FLASH_SCRIPT} 6 1 0 600",
        f"python3 {REMOTE_FLASH_SCRIPT} 6 1 1 600",
    ]


def test_first_board_failure_stops_remaining_boards(tmp_path: Path) -> None:
    """任一板失败立即停止，不再烧写后续板。"""
    device = FakeDevice()
    device.responses.append(
        (
            "python3 /home/uf/joint_lite6_flash_tool/flash.py 6 1 ",
            RemoteCommandResult(0, stdout=FAIL_OUTPUT),
        )
    )
    tool = _tool(tmp_path)
    boards = [_board(board_id, tmp_path) for board_id in (1, 2, 3)]

    session = tool.flash(device, _context(tmp_path), boards)

    assert [board.board_id for board in session.boards] == [1]
    assert session.failed_board is not None
    assert session.failed_board.board_id == 1
    assert not any("flash.py 6 2 " in c for c in device.commands)


def test_board_failure_is_logged_as_warning(tmp_path: Path) -> None:
    """模块级烧写失败记 WARNING；设备级唯一 ERROR 由批次层输出。"""
    reporter = RecordingProgressReporter()
    device = FakeDevice()
    device.responses.append(("python3 ", RemoteCommandResult(0, stdout=FAIL_OUTPUT)))
    _archive(tmp_path)
    tool = ControllerFlashTool(reporter=reporter)

    tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert any(
        record.level == "warning" and "board 1 failed" in record.message
        for record in reporter.records
    )
    assert all(record.level != "error" for record in reporter.records)


def test_missing_marker_is_failure(tmp_path: Path) -> None:
    device = FakeDevice()
    device.responses.append(("python3 ", RemoteCommandResult(0, stdout="no marker here")))
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is False
    assert session.boards[0].flag is FlagState.MISSING
    assert "no ALL_SUCCEED_FLAG" in (session.boards[0].reason or "")


def test_nonzero_exit_is_failure_even_with_true_marker(tmp_path: Path) -> None:
    """双判据：标记为 T 但退出码非零仍算失败。"""
    device = FakeDevice()
    device.responses.append(("python3 ", RemoteCommandResult(1, stdout=OK_OUTPUT)))
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is False
    assert "exited with status 1" in (session.boards[0].reason or "")


def test_false_marker_is_failure(tmp_path: Path) -> None:
    device = FakeDevice()
    device.responses.append(("python3 ", RemoteCommandResult(0, stdout=FAIL_OUTPUT)))
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is False
    assert session.boards[0].flag is FlagState.FALSE


def test_conflicting_markers_are_failure(tmp_path: Path) -> None:
    """生产 wrapper 看到 T 后不再重置；这里更严格，矛盾值直接失败。"""
    device = FakeDevice()
    output = f"{OK_OUTPUT}\n{FAIL_OUTPUT}"
    device.responses.append(("python3 ", RemoteCommandResult(0, stdout=output)))
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is False
    assert session.boards[0].flag is FlagState.CONFLICTING


def test_single_succeed_flag_failure_is_failure(tmp_path: Path) -> None:
    """``SINGLE_SUCCEED_FLAG:F,3,`` 必须被视为失败。"""
    device = FakeDevice()
    output = f"{OK_OUTPUT}\n[JointUpgrade] SINGLE_SUCCEED_FLAG:F,3,"
    device.responses.append(("python3 ", RemoteCommandResult(0, stdout=output)))
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(3, tmp_path)])

    assert session.succeeded is False
    assert "SINGLE_SUCCEED_FLAG" in (session.boards[0].reason or "")


def test_marker_in_stderr_is_accepted(tmp_path: Path) -> None:
    """``ymodem.py`` 默认把 INFO 打到 stderr，标记可能出现在 stderr。"""
    device = FakeDevice()
    device.responses.append(("python3 ", RemoteCommandResult(0, stderr=OK_OUTPUT)))
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is True


def test_end_io_requires_parseable_io_version(tmp_path: Path) -> None:
    """含 9 号板时必须提供可解析的末端版本，否则阻断。"""
    device = FakeDevice()
    tool = _tool(tmp_path)

    session = tool.flash(
        device,
        _context(tmp_path),
        [_board(9, tmp_path)],
        io_version=Version.absent(),
    )

    assert session.succeeded is False
    assert session.failure_step == "check_io_version"
    assert device.commands == []


def test_end_io_passes_io_version_to_flash_py(tmp_path: Path) -> None:
    device = FakeDevice()
    tool = _tool(tmp_path)

    session = tool.flash(
        device,
        _context(tmp_path),
        [_board(9, tmp_path)],
        io_version=Version.parse("3.1.7"),
    )

    assert session.succeeded is True
    command = next(c for c in device.commands if c.startswith("python3 "))
    assert command.endswith(" 9 0 600 3.1.7")


def test_end_io_without_io_version_does_not_guess(tmp_path: Path) -> None:
    """不传 io_version 时不能编造默认值。"""
    device = FakeDevice()
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(9, tmp_path)])

    assert session.succeeded is False
    assert session.failure_step == "check_io_version"


def test_unsupported_board_ids_are_rejected(tmp_path: Path) -> None:
    """板号 8（FT）与 12（基板）不在现行生产范围。"""
    device = FakeDevice()
    tool = _tool(tmp_path)

    for board_id in (8, 12):
        session = tool.flash(device, _context(tmp_path), [_board(board_id, tmp_path)])
        assert session.succeeded is False
        assert session.failure_step == "check_boards"
    assert device.commands == []


def test_duplicate_board_ids_are_rejected(tmp_path: Path) -> None:
    device = FakeDevice()
    tool = _tool(tmp_path)
    board = _board(1, tmp_path)

    session = tool.flash(device, _context(tmp_path), [board, board])

    assert session.failure_step == "check_boards"
    assert "duplicate" in (session.reason or "")


def test_empty_board_list_is_rejected(tmp_path: Path) -> None:
    device = FakeDevice()
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [])

    assert session.succeeded is False
    assert session.failure_step == "check_boards"


def test_enabled_motor_blocks_flash_before_any_upload(tmp_path: Path) -> None:
    """机械臂未断使能时拒绝烧写，且不上传、不执行任何命令。"""
    device = FakeDevice()
    device.motor_enable_states = (False, True, False, False, False, False)
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is False
    assert session.failure_step == "check_motor_enable"
    assert session.error_code is ErrorCode.DEVICE_NOT_DISABLED
    assert "axes [2]" in (session.reason or "")
    assert "the production procedure requires the arm to be disabled" in (session.reason or "")
    assert device.uploads == []
    assert device.commands == []
    assert device.motor_enable_reads == 1


def test_end_io_flash_does_not_require_disabled_arm(tmp_path: Path) -> None:
    """断使能只约束关节烧写；末端板不读取、也不因使能而阻断。"""
    device = FakeDevice()
    device.motor_enable_states = (True,) * 6
    tool = _tool(tmp_path)

    session = tool.flash(
        device,
        _context(tmp_path),
        [_board(9, tmp_path)],
        io_version=Version.parse("3.1.7"),
    )

    assert session.succeeded is True
    assert device.motor_enable_reads == 0


def test_safe_and_pwr_flash_do_not_require_disabled_arm(tmp_path: Path) -> None:
    device = FakeDevice()
    device.motor_enable_states = (True,) * 6
    tool = _tool(tmp_path)

    session = tool.flash(
        device,
        _context(tmp_path),
        [_board(10, tmp_path), _board(11, tmp_path)],
    )

    assert session.succeeded is True
    assert device.motor_enable_reads == 0


def test_unknown_motor_enable_state_blocks_flash(tmp_path: Path) -> None:
    """使能状态读不到时阻断，不能把未知当成断使能。"""
    device = FakeDevice()
    device.fail_motor_enable_read = True
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is False
    assert session.failure_step == "check_motor_enable"
    assert session.error_code is ErrorCode.DEVICE_READ_FAILED
    assert device.uploads == []


def test_motor_enable_state_must_cover_every_axis(tmp_path: Path) -> None:
    device = FakeDevice()
    device.motor_enable_states = (False, False)
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is False
    assert session.failure_step == "check_motor_enable"
    assert "cover 2 axes" in (session.reason or "")
    assert device.uploads == []


def test_remote_bin_names_match_production(tmp_path: Path) -> None:
    """远端 BIN 名必须与生产工具一致。"""
    assert BOARD_SPECS[1].remote_bin == "uf_servo_app.bin"
    assert BOARD_SPECS[7].remote_bin == "uf_servo_app.bin"
    assert BOARD_SPECS[9].remote_bin == "io_board_app.bin"
    assert BOARD_SPECS[10].remote_bin == "safe_board_app.bin"
    assert BOARD_SPECS[11].remote_bin == "pwr_control_app.bin"
    assert 8 not in BOARD_SPECS
    assert 12 not in BOARD_SPECS


def test_bin_uploaded_under_fixed_remote_name(tmp_path: Path) -> None:
    device = FakeDevice()
    tool = _tool(tmp_path)
    board = _board(9, tmp_path)

    tool.flash(
        device,
        _context(tmp_path),
        [board],
        io_version=Version.parse("3.1.7"),
    )

    targets = {remote for _, remote in device.uploads}
    assert f"{REMOTE_TOOL_DIR}/io_board_app.bin" in targets


def test_shared_servo_bin_is_uploaded_once(tmp_path: Path) -> None:
    """7 个关节共用 ``uf_servo_app.bin``；不得重复上传同一个文件 7 次。"""
    device = FakeDevice()
    tool = _tool(tmp_path)
    boards = [_board(axis, tmp_path) for axis in range(1, 8)]

    tool.flash(device, _context(tmp_path), boards)

    servo_uploads = [remote for _, remote in device.uploads if remote.endswith("uf_servo_app.bin")]
    assert len(servo_uploads) == 1


def test_each_distinct_bin_is_uploaded_once(tmp_path: Path) -> None:
    """四类驱动板各上传一次，共 4 个 BIN。"""
    device = FakeDevice()
    tool = _tool(tmp_path)
    boards = [_board(1, tmp_path), _board(9, tmp_path), _board(10, tmp_path), _board(11, tmp_path)]

    tool.flash(device, _context(tmp_path), boards, io_version=Version.parse("3.1.7"))

    bin_uploads = [remote for _, remote in device.uploads if remote.startswith(REMOTE_TOOL_DIR)]
    assert len(bin_uploads) == 4
    assert len(set(bin_uploads)) == 4


def test_every_board_still_runs_flash_py_once(tmp_path: Path) -> None:
    """上传去重不能减少烧写调用次数：每块板仍各执行一次 flash.py。"""
    device = FakeDevice()
    tool = _tool(tmp_path)
    boards = [_board(axis, tmp_path) for axis in range(1, 8)]

    tool.flash(device, _context(tmp_path), boards)

    flash_calls = [c for c in device.commands if c.startswith(f"python3 {REMOTE_FLASH_SCRIPT} ")]
    assert len(flash_calls) == 7
    assert len(set(flash_calls)) == 7, "每条命令的板号必须不同"


def test_archive_is_uploaded_and_extracted_with_absolute_target(tmp_path: Path) -> None:
    device = FakeDevice()
    tool = _tool(tmp_path)

    tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    remotes = [remote for _, remote in device.uploads]
    assert "/home/uf/tmp-joint-flash-tool" in remotes
    extract = next(c for c in device.commands if c.startswith("tar -xhvf"))
    assert extract.endswith("-C /home/uf")


def test_wrong_archive_is_rejected_before_upload(tmp_path: Path) -> None:
    """归档缺少烧写脚本时不上传，直接失败。"""
    _archive(tmp_path, members=("joint_lite6_flash_tool/flash.py",))
    device = FakeDevice()

    session = ControllerFlashTool().flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is False
    assert session.failure_step == "flash_tool"
    assert device.uploads == []


def test_missing_archive_is_rejected(tmp_path: Path) -> None:
    device = FakeDevice()

    session = ControllerFlashTool().flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is False
    assert device.uploads == []


def test_upload_failure_aborts_before_flash(tmp_path: Path) -> None:
    device = FakeDevice()
    device.fail_upload = True
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is False
    assert session.failure_step == "transfer"
    assert not any("flash.py" in c for c in device.commands)


def test_extract_failure_aborts_before_flash(tmp_path: Path) -> None:
    device = FakeDevice()
    device.responses.append(("tar -xhvf", RemoteCommandResult(2, stderr="tar: corrupt")))
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is False
    assert session.failure_step == "extract_flash_tool"
    assert not any("flash.py" in c for c in device.commands)


def test_manual_inspection_flag_set_on_any_board_failure(tmp_path: Path) -> None:
    """失败时必须提示人工检查：现场可能停在驱动已切换、服务已停止的状态。"""
    device = FakeDevice()
    device.responses.append(("python3 ", RemoteCommandResult(0, stdout=FAIL_OUTPUT)))
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.needs_manual_inspection() is True


def test_no_manual_inspection_on_success(tmp_path: Path) -> None:
    device = FakeDevice()
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    assert session.needs_manual_inspection() is False


def test_no_driver_switch_or_recovery_commands(tmp_path: Path) -> None:
    """不得自行执行 rmmod/insmod/modprobe 或重启服务（生产逻辑也无恢复）。"""
    device = FakeDevice()
    tool = _tool(tmp_path)

    tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    joined = " ".join(device.commands)
    for forbidden in ("rmmod", "insmod", "modprobe", "reboot", "systemctl"):
        assert forbidden not in joined


def test_output_tail_is_redacted_and_bounded(tmp_path: Path) -> None:
    device = FakeDevice()
    lines = [f"line {i}" for i in range(100)]
    lines.append("password=hunter2")
    device.responses.append(
        ("flash.py", RemoteCommandResult(0, stdout=FAIL_OUTPUT, stderr="\n".join(lines)))
    )
    tool = _tool(tmp_path)

    session = tool.flash(device, _context(tmp_path), [_board(1, tmp_path)])

    tail = session.boards[0].output_tail
    assert len(tail) <= 20
    assert not any("hunter2" in line for line in tail)


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        (OK_OUTPUT, FlagState.TRUE),
        (FAIL_OUTPUT, FlagState.FALSE),
        ("", FlagState.MISSING),
        (f"{OK_OUTPUT}\n{FAIL_OUTPUT}", FlagState.CONFLICTING),
        (f"{OK_OUTPUT}\n{OK_OUTPUT}", FlagState.TRUE),
    ],
)
def test_parse_all_succeed_flag(stdout: str, expected: FlagState) -> None:
    result = RemoteCommandResult(0, stdout=stdout)
    assert parse_all_succeed_flag(result) is expected


def test_parse_single_succeed_flags() -> None:
    result = RemoteCommandResult(
        0,
        stdout=(
            "[JointUpgrade] SINGLE_SUCCEED_FLAG:T,9,\n"
            "[JointUpgrade] SINGLE_SUCCEED_FLAG:F,1,\n"
            "[JointUpgrade] SINGLE_SUCCEED_FLAG:junk\n"
        ),
    )
    assert parse_single_succeed_flags(result) == [(9, True), (1, False)]


def test_all_succeed_marker_constant() -> None:
    """标记文本必须与 flash.py 一致。"""
    assert ALL_SUCCEED_MARKER == "ALL_SUCCEED_FLAG:"


def test_required_members_match_the_real_archive() -> None:
    """回归：归档校验清单必须与本仓库的 ``arm_tool.tar.gz`` 实际内容一致。

    只读检查，不解压、不执行。归档缺失时跳过，避免在无样本的检出上失败。
    """
    from xarm_upgrader.upgrades.drivers.flash_tool import REQUIRED_ARCHIVE_MEMBERS

    root = Path(__file__).resolve().parents[2]
    archive = root / "tools" / "arm_tool.tar.gz"
    if not archive.is_file():
        pytest.skip("arm_tool.tar.gz is not present in this checkout")

    with tarfile.open(archive, "r:*") as handle:
        names = set(handle.getnames())
    for member in REQUIRED_ARCHIVE_MEMBERS:
        assert member in names, f"archive is missing {member}"


def test_real_archive_passes_local_validation() -> None:
    """``_validate_archive`` 必须接受真实归档。"""
    from xarm_upgrader.upgrades.drivers.flash_tool import _validate_archive

    root = Path(__file__).resolve().parents[2]
    archive = root / "tools" / "arm_tool.tar.gz"
    if not archive.is_file():
        pytest.skip("arm_tool.tar.gz is not present in this checkout")

    _validate_archive(archive)  # 不抛异常即通过


# ---------------------------------------------------------------------------
# x86_64 工具路径
# ---------------------------------------------------------------------------


def test_x86_command_uses_1300_tool_without_sudo(tmp_path: Path) -> None:
    """x86_64 使用 x86_tool / joint_1300_flash_tool，命令按旧生产工具追加 1。"""
    _archive(tmp_path, architecture=Architecture.X86_64)
    device = FakeDevice()
    tool = ControllerFlashTool()

    session = tool.flash(device, _x86_context(tmp_path), [_board(1, tmp_path)])

    assert session.succeeded is True
    command = next(c for c in device.commands if c.startswith("python3 "))
    assert command == "python3 /home/uf/joint_1300_flash_tool/flash.py 6 1 0 600 1"
    index = device.commands.index(command)
    assert device.command_sudo[index] is False
    assert "/home/uf/tmp-joint-flash-tool" in [remote for _, remote in device.uploads]
    assert any(
        remote == "/home/uf/joint_1300_flash_tool/uf_servo_app.bin"
        for _, remote in device.uploads
    )
    assert any(c == "rm -rf /home/uf/joint_1300_flash_tool" for c in device.commands)


def test_x86_retry_switches_to_hard_reboot_argument(tmp_path: Path) -> None:
    """x86 同样按生产工具策略在第 4 次尝试改用硬重启参数。"""
    _archive(tmp_path, architecture=Architecture.X86_64)
    device = FakeDevice()
    device.flash_responses = [
        RemoteCommandResult(0, stdout=FAIL_OUTPUT),
        RemoteCommandResult(0, stdout=FAIL_OUTPUT),
        RemoteCommandResult(0, stdout=FAIL_OUTPUT),
        RemoteCommandResult(0, stdout=OK_OUTPUT),
    ]

    session = ControllerFlashTool().flash(
        device,
        _x86_context(tmp_path, driver_retry=3),
        [_board(1, tmp_path)],
    )

    assert session.succeeded is True
    assert session.boards[0].attempts == 4
    commands = [c for c in device.commands if c.startswith("python3 ")]
    assert commands[-1] == "python3 /home/uf/joint_1300_flash_tool/flash.py 6 1 1 600 1"


def test_x86_arm_archive_is_not_accepted_for_x86_controller(tmp_path: Path) -> None:
    """架构决定归档名；x86 控制器不能用 arm_tool.tar.gz 顶替。"""
    _archive(tmp_path)
    device = FakeDevice()

    session = ControllerFlashTool().flash(
        device,
        _x86_context(tmp_path),
        [_board(1, tmp_path)],
    )

    assert session.succeeded is False
    assert session.failure_step == "flash_tool"
    assert device.uploads == []


def test_x86_board_9_does_not_require_io_version(tmp_path: Path) -> None:
    """x86 工具不使用 io_version；9 号板缺少该值时仍可下发命令。"""
    _archive(tmp_path, architecture=Architecture.X86_64)
    device = FakeDevice()
    board9 = BoardRequest(board_id=9, package=_package(tmp_path))

    session = ControllerFlashTool().flash(
        device,
        _x86_context(tmp_path),
        [board9],
        io_version=None,
    )

    assert session.succeeded is True
    command = next(c for c in device.commands if c.startswith("python3 "))
    assert command == "python3 /home/uf/joint_1300_flash_tool/flash.py 6 9 0 600 1"


def test_real_x86_archive_passes_local_validation() -> None:
    """``x86_tool.tar.gz`` 的必需成员清单与仓库真实归档一致。"""
    from xarm_upgrader.upgrades.drivers.flash_tool import (
        _validate_archive,
        profile_for_architecture,
    )

    root = Path(__file__).resolve().parents[2]
    archive = root / "tools" / "x86_tool.tar.gz"
    if not archive.is_file():
        pytest.skip("x86_tool.tar.gz is not present in this checkout")
    profile = profile_for_architecture(Architecture.X86_64)
    _validate_archive(archive, profile.required_members)
    with tarfile.open(archive, "r:*") as handle:
        names = set(handle.getnames())
    for member in profile.required_members:
        assert member in names, f"archive is missing {member}"
