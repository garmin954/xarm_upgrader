"""控制器端烧写工具（``flash.py``）的调用封装。

执行契约来自 `tools/arm_tool.tar.gz` 内 ``joint_lite6_flash_tool/flash.py``
与现行生产调用方 ``xarm_new_product_tool``（``firmware.py:944-1180``）：

1. 上传 ``arm_tool.tar.gz`` 为 ``/home/uf/tmp-joint-flash-tool``；
2. ``sudo rm -rf /home/uf/joint_lite6_flash_tool``，再 ``tar -xhvf`` 解压；
3. 按板号把 BIN 上传为固定远端名；
4. 每块板执行一次
   ``sudo python3 .../flash.py {axis} {board_id} {0} {600} [{io_version}]``；
5. 成功判据：输出含 ``ALL_SUCCEED_FLAG:T`` **且**进程退出码为 0。

失败策略（与生产一致，见 ``DRIVER_FLASH.md §9.1``）：停止当前设备，不重试、
不恢复 ``amba-pl011``、不重启被 kill 的服务、不整机重启。恢复交给现场人员
按平台确认的步骤执行。

**重要事实**：随包的 ``flash.py`` 在 ``__main__`` 中**没有** ``sys.exit(succeed)``
（``flash.py:196-215``），因此烧写失败时进程退出码仍是 0。退出码判据只能拦住
解释器崩溃（语法错误、导入失败、未捕获异常导致的非零退出），**不能**证明
烧写成功。真正的判据只有 ``ALL_SUCCEED_FLAG:T``，且它本身也只表示 YMODEM
完成（见 ``protocol-confirmation.md §7``）。版本正确性必须在整机重启后复检。

本模块不部署归档内的 ``amba-pl011_official.ko``：DG1000 镜像已预置匹配内核的
模块，归档内那份面向 ``5.10.92-rt60-...``，部署会造成内核不匹配。
"""

from __future__ import annotations

import re
import tarfile
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from xarm_upgrader.application.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import (
    RemoteCommandError,
    ResourceValidationError,
    TransferError,
    UpgradeError,
    VersionPolicyError,
)
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallStep, UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.policies.boot import end_io_boot_id
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.infrastructure.logging.redaction import redact_text
from xarm_upgrader.infrastructure.ssh.output import OUTPUT_TAIL_LINES, collect_output_tail

REMOTE_HOME = "/home/uf"
REMOTE_ARCHIVE_NAME = "tmp-joint-flash-tool"
REMOTE_TOOL_DIR = "/home/uf/joint_lite6_flash_tool"
REMOTE_FLASH_SCRIPT = f"{REMOTE_TOOL_DIR}/flash.py"

#: 归档内必须存在的成员；用于在本地发现"传错包"，而不是等远端解压后失败。
REQUIRED_ARCHIVE_MEMBERS = (
    "joint_lite6_flash_tool/flash.py",
    "joint_lite6_flash_tool/joint_flash/joint_update2.py",
    "joint_lite6_flash_tool/joint_flash/ymodem.py",
)

#: 板号 -> 远端 BIN 文件名。板号 8（FT）与 12（基板）不在现行生产范围。
REMOTE_BIN_BY_BOARD: dict[int, str] = {
    **{board: "uf_servo_app.bin" for board in range(1, 8)},
    9: "io_board_app.bin",
    10: "safe_board_app.bin",
    11: "pwr_control_app.bin",
}

#: 板号 -> 产生该板请求的模块。
ITEM_BY_BOARD: dict[int, UpgradeItemType] = {
    **{board: UpgradeItemType.SERVO for board in range(1, 8)},
    9: UpgradeItemType.END_IO,
    10: UpgradeItemType.SAFE,
    11: UpgradeItemType.PWR,
}

#: ``flash.py`` 成功标记。
ALL_SUCCEED_MARKER = "ALL_SUCCEED_FLAG:"
SINGLE_SUCCEED_MARKER = "SINGLE_SUCCEED_FLAG:"
#: 生产 wrapper 固定的第 3/4 参数：``flash.py`` 实际未使用，但命令行契约固定。
FLASH_ARG_SOFT_RESET = 0
FLASH_ARG_HARD_REBOOT_TIMES = 600


class FlagState(str, Enum):
    """``ALL_SUCCEED_FLAG`` 的解析结果。"""

    TRUE = "T"
    FALSE = "F"
    MISSING = "missing"
    CONFLICTING = "conflicting"


@dataclass(frozen=True, slots=True)
class BoardRequest:
    """一块待烧写板卡及其本地 BIN。"""

    board_id: int
    package: Package

    @property
    def item(self) -> UpgradeItemType:
        return ITEM_BY_BOARD[self.board_id]

    @property
    def remote_bin_name(self) -> str:
        return REMOTE_BIN_BY_BOARD[self.board_id]


@dataclass(frozen=True, slots=True)
class FlashOutputVerdict:
    """一次 ``flash.py`` 输出的解析与判定结果。

    与 ``BoardFlashResult`` 分开，便于用归档的真实 stdout/stderr 回放判定，
    而不需要构造设备、包或上下文。
    """

    succeeded: bool
    flag: FlagState
    single: tuple[tuple[int, bool], ...]
    failures: tuple[str, ...]
    error_code: ErrorCode | None = None

    @property
    def reason(self) -> str | None:
        """返回可直接写入报告的失败原因；成功时为 ``None``。"""
        return "; ".join(self.failures) if self.failures else None


@dataclass(frozen=True, slots=True)
class BoardFlashResult:
    """单块板的烧写结果。"""

    board_id: int
    item: UpgradeItemType
    succeeded: bool
    exit_status: int | None = None
    flag: FlagState = FlagState.MISSING
    failure_step: str | None = None
    error_code: ErrorCode | None = None
    reason: str | None = None
    output_tail: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FlashSession:
    """一次设备级烧写会话：准备阶段 + 逐板结果。"""

    boards: tuple[BoardFlashResult, ...]
    prepare_steps: tuple[InstallStep, ...] = ()
    failure_step: str | None = None
    error_code: ErrorCode | None = None
    reason: str | None = None

    @property
    def succeeded(self) -> bool:
        return (
            self.failure_step is None
            and bool(self.boards)
            and all(board.succeeded for board in self.boards)
        )

    @property
    def failed_board(self) -> BoardFlashResult | None:
        return next((board for board in self.boards if not board.succeeded), None)

    def needs_manual_inspection(self) -> bool:
        """是否应标记"需人工检查"。

        ``flash.py`` 在失败路径不恢复驱动与服务，且不 ``sys.exit``，因此只要
        有板卡失败，现场就可能停留在"驱动已切换、服务已停止"的状态。
        """
        return any(not board.succeeded for board in self.boards)


class ControllerFlashTool:
    """在控制器上调用 ``flash.py``；每块板只调用一次。"""

    def __init__(
        self,
        *,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._reporter = reporter

    def flash(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        boards: list[BoardRequest],
        *,
        io_version: object | None = None,
    ) -> FlashSession:
        """准备工具并逐板烧写。

        ``boards`` 必须非空且板号唯一；顺序即执行顺序，调用方负责按
        Firmware → Studio → Servo → End IO → Safe → PWR 排列。
        ``io_version`` 只在包含 9 号末端板时必需，且必须可解析。
        """
        if not boards:
            return FlashSession(
                boards=(),
                failure_step="check_boards",
                error_code=ErrorCode.FLASH_PROTOCOL_FAILED,
                reason="no board was requested for flashing",
            )
        duplicate = _duplicate_board_ids(boards)
        if duplicate:
            return FlashSession(
                boards=(),
                failure_step="check_boards",
                error_code=ErrorCode.FLASH_PROTOCOL_FAILED,
                reason=f"duplicate board ids in one flash session: {duplicate}",
            )
        unsupported = [board.board_id for board in boards if board.board_id not in ITEM_BY_BOARD]
        if unsupported:
            return FlashSession(
                boards=(),
                failure_step="check_boards",
                error_code=ErrorCode.FLASH_PROTOCOL_FAILED,
                reason=(
                    f"unsupported board ids: {unsupported}; board 8 (FT) and 12 (base) "
                    "are outside the current production scope"
                ),
            )

        if _needs_motor_gate(boards):
            # 断使能只是关节（Servo，板号 1-7）烧写的前置条件；末端/安全/
            # 电源板不在生产“断开电机”流程内，不读取也不阻断。
            self._reporter.for_device(str(getattr(device, "ip", "-")), boards[0].item.value).info(
                "checking that every joint is disabled before flashing"
            )
            disabled = self._check_motors_disabled(device, context)
            if disabled is not None:
                # 具体原因由模块汇总和设备最终结果统一输出；这里只留调试
                # 细节，避免同一个门禁失败在日志里重复出现多条 ERROR。
                self._reporter.for_device(
                    str(getattr(device, "ip", "-")), boards[0].item.value
                ).debug("motor enable gate refused flashing: %s", disabled.reason)
                return disabled

        io_text = self._resolve_io_version(boards, io_version)
        if isinstance(io_text, _InvalidIoVersion):
            return FlashSession(
                boards=(),
                failure_step="check_io_version",
                error_code=ErrorCode.FLASH_PROTOCOL_FAILED,
                reason=(
                    "board 9 (end io) requires a parseable end io version to choose the "
                    f"boot id, got {io_version!r}"
                ),
            )

        steps: list[InstallStep] = []
        ip = str(getattr(device, "ip", "-"))
        prepare_log = self._reporter.for_device(ip, boards[0].item.value)
        try:
            prepare_log.info("preparing the flash tool archive")
            steps.append(self._upload_tool(device, context))
            steps.append(self._extract_tool(device, context))
            prepare_log.info("flash tool ready")
            # 同一远端名只上传一次：7 个关节共用 uf_servo_app.bin，
            # 逐板上传会把同一个文件重复传输 7 次（最大 122 KB × 7）。
            uploaded: set[str] = set()
            for board in boards:
                if board.remote_bin_name in uploaded:
                    continue
                self._reporter.for_device(ip, board.item.value).info(
                    "uploading board %d binary %s",
                    board.board_id,
                    board.remote_bin_name,
                )
                steps.append(self._upload_bin(device, context, board))
                uploaded.add(board.remote_bin_name)
        except (TransferError, ResourceValidationError, RemoteCommandError) as exc:
            # 模块失败用 WARNING；唯一的设备级 ERROR 由批次层输出。
            prepare_log.warning("flash preparation failed: %s", exc)
            return FlashSession(
                boards=(),
                prepare_steps=tuple(steps),
                failure_step=exc.stage or "prepare",
                error_code=exc.code,
                reason=str(exc),
            )

        results: list[BoardFlashResult] = []
        for board in boards:
            board_log = self._reporter.for_device(ip, board.item.value)
            board_log.info("flashing board %d", board.board_id)
            board_started = time.monotonic()
            result = self._flash_one(device, context, board, io_text)
            elapsed = time.monotonic() - board_started
            results.append(result)
            if result.succeeded:
                board_log.info("board %d flashed in %.1fs", board.board_id, elapsed)
            else:
                board_log.warning(
                    "board %d failed in %.1fs: %s",
                    board.board_id,
                    elapsed,
                    result.reason or "no detail",
                )
                # 任一板失败立即停止，不继续后续板卡（DRIVER_FLASH §8）。
                break
        return FlashSession(
            boards=tuple(results),
            prepare_steps=tuple(steps),
            failure_step=None if all(r.succeeded for r in results) else results[-1].failure_step,
            error_code=None if all(r.succeeded for r in results) else results[-1].error_code,
            reason=None if all(r.succeeded for r in results) else results[-1].reason,
        )

    def _check_motors_disabled(
        self,
        device: DeviceSession,
        context: UpgradeContext,
    ) -> FlashSession | None:
        """烧写前置条件：全部关节必须处于断使能状态。

        生产工具（``xarm_new_product_tool`` 关节烧写页）要求先断使能；真机
        已确认机械臂仍使能时烧写会以 ``ALL_SUCCEED_FLAG:F`` 失败。这里在
        上传任何文件之前阻断，避免把控制器留在"驱动已切换、服务已停止"
        的失败现场。

        使能状态读不到时同样阻断——不能把"未知"当成"断使能"。
        """
        try:
            states = device.read_motor_enable_states()
        except UpgradeError as exc:
            return FlashSession(
                boards=(),
                failure_step="check_motor_enable",
                error_code=exc.code,
                reason=f"cannot verify that the arm is disabled: {exc}",
            )

        axis_count = context.device.axis_count
        if len(states) < axis_count:
            return FlashSession(
                boards=(),
                failure_step="check_motor_enable",
                error_code=ErrorCode.DEVICE_READ_FAILED,
                reason=(
                    f"motor enable states cover {len(states)} axes but the device "
                    f"reports {axis_count}; refusing to flash"
                ),
            )

        enabled = [axis for axis, state in enumerate(states[:axis_count], start=1) if state]
        if enabled:
            return FlashSession(
                boards=(),
                failure_step="check_motor_enable",
                error_code=ErrorCode.DEVICE_NOT_DISABLED,
                reason=(
                    f"joint motors are enabled on axes {enabled}; the production "
                    "procedure requires the arm to be disabled before flashing. "
                    "Disable the arm from the controller/Studio (motion enable off) "
                    "while keeping the controller in its normal state; do not press "
                    "the emergency stop, because the controller cannot read driver "
                    "versions in that state and the next preflight fails with code "
                    "10. Verify the arm is still disabled, then retry"
                ),
            )
        return None

    def _upload_tool(self, device: DeviceSession, context: UpgradeContext) -> InstallStep:
        """上传并本地校验烧写工具归档。"""
        archive = Path(context.flash_tool_dir) / "arm_tool.tar.gz"
        _validate_archive(archive)
        remote = f"{REMOTE_HOME}/{REMOTE_ARCHIVE_NAME}"
        device.upload_file(archive, remote, timeout_s=context.transfer_timeout_s)
        return InstallStep(name="upload_flash_tool", message=archive.name)

    def _extract_tool(self, device: DeviceSession, context: UpgradeContext) -> InstallStep:
        """删除旧目录并解压到 ``/home/uf``。

        生产工具依赖 SSH 会话的默认工作目录就是 ``/home/uf``；这里显式加
        ``-C /home/uf``，避免因工作目录不同把文件解到别处。
        """
        _require_ok(
            device,
            f"rm -rf {REMOTE_TOOL_DIR}",
            context,
            step="extract_flash_tool",
            stage="extract_flash_tool",
            sudo=True,
        )
        _require_ok(
            device,
            f"tar -xhvf {REMOTE_HOME}/{REMOTE_ARCHIVE_NAME} -C {REMOTE_HOME}",
            context,
            step="extract_flash_tool",
            stage="extract_flash_tool",
        )
        _require_ok(
            device,
            f"rm -f {REMOTE_HOME}/{REMOTE_ARCHIVE_NAME}",
            context,
            step="extract_flash_tool",
            stage="extract_flash_tool",
        )
        _require_ok(
            device,
            f"test -f {REMOTE_FLASH_SCRIPT}",
            context,
            step="extract_flash_tool",
            stage="extract_flash_tool",
        )
        return InstallStep(name="extract_flash_tool", message=REMOTE_TOOL_DIR)

    def _upload_bin(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        board: BoardRequest,
    ) -> InstallStep:
        path = Path(board.package.path)
        if not path.is_file():
            raise ResourceValidationError(
                f"driver package does not exist: {path}",
                stage="upload_bin",
            )
        device.upload_file(
            path,
            f"{REMOTE_TOOL_DIR}/{board.remote_bin_name}",
            timeout_s=context.transfer_timeout_s,
        )
        return InstallStep(name=f"upload_bin_{board.board_id}", message=board.remote_bin_name)

    def _flash_one(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        board: BoardRequest,
        io_text: str | None,
    ) -> BoardFlashResult:
        """执行一次 ``flash.py``；不做任何重试。"""
        command = self._build_command(context, board, io_text)
        result = device.execute_command(
            command,
            timeout_s=context.command_timeout_s,
            sudo=True,
        )
        verdict = evaluate_flash_output(result)
        tail = _tail(result)

        if not verdict.succeeded:
            return BoardFlashResult(
                board_id=board.board_id,
                item=board.item,
                succeeded=False,
                exit_status=result.exit_status,
                flag=verdict.flag,
                failure_step="flash",
                error_code=verdict.error_code,
                reason=verdict.reason,
                output_tail=tail,
            )
        return BoardFlashResult(
            board_id=board.board_id,
            item=board.item,
            succeeded=True,
            exit_status=result.exit_status,
            flag=verdict.flag,
            output_tail=tail,
        )

    @staticmethod
    def _build_command(
        context: UpgradeContext,
        board: BoardRequest,
        io_text: str | None,
    ) -> str:
        """拼出 ``flash.py`` 命令行。

        ``io_version`` 是第 5 个可选参数，``flash.py`` 只在板号 9 时读取它。
        没有可靠值时**省略**该参数，而不是塞一个默认值去猜 Boot ID。
        """
        parts = [
            "python3",
            REMOTE_FLASH_SCRIPT,
            str(context.device.axis_count),
            str(board.board_id),
            str(FLASH_ARG_SOFT_RESET),
            str(FLASH_ARG_HARD_REBOOT_TIMES),
        ]
        if io_text is not None:
            parts.append(io_text)
        return " ".join(parts)

    @staticmethod
    def _resolve_io_version(
        boards: list[BoardRequest], io_version: object
    ) -> str | _InvalidIoVersion | None:
        """决定是否向 ``flash.py`` 传 ``io_version``。

        只有包含 9 号板时才需要它；此时必须可解析（``'*.*.*'`` 不可解析）。
        """
        needs_io = any(board.board_id == 9 for board in boards)
        normalized = getattr(io_version, "normalized", None)
        if not needs_io:
            # 不需要时只在确实可解析的情况下顺带传入，绝不编造。
            return normalized if isinstance(normalized, str) else None
        if not isinstance(normalized, str):
            return _IO_VERSION_INVALID
        if not isinstance(io_version, Version):
            return _IO_VERSION_INVALID
        try:
            end_io_boot_id(io_version)
        except VersionPolicyError:
            return _IO_VERSION_INVALID
        return normalized


class _InvalidIoVersion:
    """``io_version`` 不可用的哨兵值。"""

    __slots__ = ()

    def __repr__(self) -> str:
        return "<invalid io_version>"


_IO_VERSION_INVALID = _InvalidIoVersion()


def parse_all_succeed_flag(result: RemoteCommandResult) -> FlagState:
    """解析 ``ALL_SUCCEED_FLAG``。

    要求至少出现一次，且所有出现位置的值一致为 ``T``。生产 wrapper 一旦看到
    ``T`` 就不再重置为 ``F``；这里更严格：出现矛盾值即视为失败。
    """
    values = _flag_values(result, ALL_SUCCEED_MARKER)
    if not values:
        return FlagState.MISSING
    unique = set(values)
    if len(unique) > 1:
        return FlagState.CONFLICTING
    return FlagState.TRUE if unique == {"T"} else FlagState.FALSE


def evaluate_flash_output(result: RemoteCommandResult) -> FlashOutputVerdict:
    """判定一次 ``flash.py`` 的 stdout/stderr 是否表示烧写成功。

    判据与生产 wrapper 不同，更严格：

    * 退出码必须为 0；
    * ``ALL_SUCCEED_FLAG:T`` 必须存在、唯一且不为 ``F``；
    * 不能出现 ``SINGLE_SUCCEED_FLAG:F,<id>``。

    退出码 0 不代表成功——``flash.py`` 的 ``__main__`` 不调用
    ``sys.exit(succeed)``，失败路径同样返回 0，只输出 ``ALL_SUCCEED_FLAG:F``。
    """
    flag = parse_all_succeed_flag(result)
    single = tuple(parse_single_succeed_flags(result))

    # 退出码只能拦住解释器崩溃：flash.py 失败时不 sys.exit(succeed)。
    failures: list[str] = []
    if not result.succeeded:
        failures.append(f"flash.py exited with status {result.exit_status}")
    if flag is FlagState.MISSING:
        failures.append(f"output has no {ALL_SUCCEED_MARKER} marker")
    elif flag is FlagState.CONFLICTING:
        failures.append(f"output has conflicting {ALL_SUCCEED_MARKER} values")
    elif flag is FlagState.FALSE:
        failures.append(f"{ALL_SUCCEED_MARKER}F reported")
    # 元组是 (board_id, succeeded)；只把 succeeded=False 视为失败。
    if any(not succeeded for _, succeeded in single):
        failures.append(f"{SINGLE_SUCCEED_MARKER} reported a failed board")

    if failures:
        return FlashOutputVerdict(
            succeeded=False,
            flag=flag,
            single=single,
            failures=tuple(failures),
            error_code=ErrorCode.FLASH_PROTOCOL_FAILED,
        )
    return FlashOutputVerdict(
        succeeded=True,
        flag=flag,
        single=single,
        failures=(),
    )


def parse_single_succeed_flags(result: RemoteCommandResult) -> list[tuple[int, bool]]:
    """解析 ``SINGLE_SUCCEED_FLAG:{T|F},{id}``。格式不符的条目忽略。"""
    entries: list[tuple[int, bool]] = []
    for value in _flag_values(result, SINGLE_SUCCEED_MARKER):
        state, _, board = value.partition(",")
        board = board.rstrip(",")
        if state not in ("T", "F") or not board.isdigit():
            continue
        entries.append((int(board), state == "T"))
    return entries


_ALL_FLAG_PATTERN = re.compile(r"ALL_SUCCEED_FLAG:([^\s]*)")
_SINGLE_FLAG_PATTERN = re.compile(r"SINGLE_SUCCEED_FLAG:([^\s]*)")


def _flag_values(result: RemoteCommandResult, marker: str) -> list[str]:
    """从 stdout/stderr 中取出某个标记后面的值。

    ``ALL_SUCCEED_FLAG`` 只取冒号后的单个字符；``SINGLE_SUCCEED_FLAG`` 取
    ``T,9,`` 这样的整段，交由上层按逗号拆分。
    """
    pattern = _ALL_FLAG_PATTERN if marker == ALL_SUCCEED_MARKER else _SINGLE_FLAG_PATTERN
    found: list[str] = []
    for text in (result.stdout, result.stderr):
        found.extend(match.group(1) for match in pattern.finditer(text))
    if marker == ALL_SUCCEED_MARKER:
        # 只保留首字符，避免 `T,` 之类的尾随标点影响判断。
        return [value[:1] for value in found]
    return found


def _tail(result: RemoteCommandResult, limit: int = OUTPUT_TAIL_LINES) -> tuple[str, ...]:
    """保留输出末尾若干行，写入报告前脱敏。"""
    return collect_output_tail(result.stdout, result.stderr, limit=limit)


def _needs_motor_gate(boards: list[BoardRequest]) -> bool:
    """只有 Servo（板号 1-7）需要烧写前断使能。"""
    return any(board.item is UpgradeItemType.SERVO for board in boards)


def _duplicate_board_ids(boards: list[BoardRequest]) -> list[int]:
    seen: set[int] = set()
    duplicates: list[int] = []
    for board in boards:
        if board.board_id in seen and board.board_id not in duplicates:
            duplicates.append(board.board_id)
        seen.add(board.board_id)
    return duplicates


def _validate_archive(archive: Path) -> None:
    """确认归档存在且包含必需的烧写脚本。"""
    if archive.is_symlink() or not archive.is_file():
        raise ResourceValidationError(
            f"flash tool archive is missing or not a regular file: {archive}",
            stage="flash_tool",
        )
    try:
        with tarfile.open(archive, "r:*") as handle:
            names = set(handle.getnames())
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ResourceValidationError(
            f"cannot read flash tool archive {archive}: {exc}",
            stage="flash_tool",
            cause=exc,
        ) from exc
    missing = [name for name in REQUIRED_ARCHIVE_MEMBERS if name not in names]
    if missing:
        raise ResourceValidationError(
            f"flash tool archive {archive} is missing {missing}; "
            "refusing to use an unexpected archive",
            stage="flash_tool",
        )


def _require_ok(
    device: DeviceSession,
    command: str,
    context: UpgradeContext,
    *,
    step: str,
    stage: str,
    sudo: bool = False,
) -> RemoteCommandResult:
    """执行一条命令，非零退出码时抛 ``RemoteCommandError``。"""
    result = device.execute_command(command, timeout_s=context.command_timeout_s, sudo=sudo)
    if not result.succeeded:
        preview = (result.stderr or result.stdout).strip()[:400] or "<no output>"
        raise RemoteCommandError(
            f"{step} failed with exit status {result.exit_status}: {redact_text(preview)}",
            stage=stage,
        )
    return result


__all__ = [
    "ALL_SUCCEED_MARKER",
    "ITEM_BY_BOARD",
    "REMOTE_BIN_BY_BOARD",
    "REMOTE_TOOL_DIR",
    "REQUIRED_ARCHIVE_MEMBERS",
    "SINGLE_SUCCEED_MARKER",
    "BoardFlashResult",
    "BoardRequest",
    "ControllerFlashTool",
    "FlagState",
    "FlashOutputVerdict",
    "FlashSession",
    "evaluate_flash_output",
    "parse_all_succeed_flag",
    "parse_single_succeed_flags",
]
