"""控制器端烧写工具 ``flash.py`` 的调用封装。

按控制器架构选择工具归档：
- aarch64：``arm_tool.tar.gz`` / ``joint_lite6_flash_tool``；
- x86_64：``x86_tool.tar.gz`` / ``joint_1300_flash_tool``。

上传并解压归档，按板号上传 BIN，逐板执行 ``flash.py``。
成功判据为输出含 ``ALL_SUCCEED_FLAG:T`` 且退出码为 0。单板失败后按
``common.retry`` 重新执行整个 ``flash.py``（不是在串口上自行发送 ``M``
重试）；重试耗尽仍失败时不恢复 ``amba-pl011``、不重启，版本在整机重启后
复检。归档内的 ``amba-pl011_official.ko`` 不部署（内核不匹配）。
"""

from __future__ import annotations

import re
import tarfile
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import (
    ArchitectureMismatchError,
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
from xarm_upgrader.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter
from xarm_upgrader.upgrades.drivers.board import BOARD_SPECS

REMOTE_HOME = "/home/uf"
REMOTE_ARCHIVE_NAME = "tmp-joint-flash-tool"


@dataclass(frozen=True, slots=True)
class FlashToolProfile:
    """一种控制器架构对应的烧写工具布局与命令契约。"""

    architecture: Architecture
    archive_name: str
    required_members: tuple[str, ...]
    remote_tool_dir: str
    remote_flash_script: str
    #: 是否以 root 执行 ``flash.py``；x86 工具内部自行调用 sudo，外层按旧工具不加 sudo。
    run_with_sudo: bool
    #: 9 号末端板是否需要当前端板版本来判定 Boot ID。
    board9_requires_io_version: bool
    #: x86 工具命令行固定追加的第 5 个参数（旧生产工具传 1）。
    fixed_extra_arg: str | None = None


_PROFILES: dict[Architecture, FlashToolProfile] = {
    Architecture.AARCH64: FlashToolProfile(
        architecture=Architecture.AARCH64,
        archive_name="arm_tool.tar.gz",
        required_members=(
            "joint_lite6_flash_tool/flash.py",
            "joint_lite6_flash_tool/joint_flash/joint_update2.py",
            "joint_lite6_flash_tool/joint_flash/ymodem.py",
        ),
        remote_tool_dir="/home/uf/joint_lite6_flash_tool",
        remote_flash_script="/home/uf/joint_lite6_flash_tool/flash.py",
        run_with_sudo=True,
        board9_requires_io_version=True,
    ),
    Architecture.X86_64: FlashToolProfile(
        architecture=Architecture.X86_64,
        archive_name="x86_tool.tar.gz",
        required_members=(
            "joint_1300_flash_tool/flash.py",
            "joint_1300_flash_tool/joint_flash/joint_update2.py",
            "joint_1300_flash_tool/joint_flash/ymodem.py",
        ),
        remote_tool_dir="/home/uf/joint_1300_flash_tool",
        remote_flash_script="/home/uf/joint_1300_flash_tool/flash.py",
        run_with_sudo=False,
        board9_requires_io_version=False,
        fixed_extra_arg="1",
    ),
}

#: 兼容导出：ARM 路径的常量；新代码应按架构取 profile。
REMOTE_TOOL_DIR = _PROFILES[Architecture.AARCH64].remote_tool_dir
REMOTE_FLASH_SCRIPT = _PROFILES[Architecture.AARCH64].remote_flash_script
REQUIRED_ARCHIVE_MEMBERS = _PROFILES[Architecture.AARCH64].required_members
#: 本地资源校验需要确认存在的工具归档。
FLASH_TOOL_ARCHIVES: tuple[str, ...] = tuple(
    profile.archive_name for profile in _PROFILES.values()
)

#: ``flash.py`` 成功标记。
ALL_SUCCEED_MARKER = "ALL_SUCCEED_FLAG:"
SINGLE_SUCCEED_MARKER = "SINGLE_SUCCEED_FLAG:"
#: ``flash.py`` 固定的第 3/4 参数：第 3 参区分软/硬重启模式，第 4 参为硬重启次数。
FLASH_ARG_SOFT_RESET = 0
FLASH_ARG_HARD_REBOOT = 1
FLASH_ARG_HARD_REBOOT_TIMES = 600
#: 旧生产工具默认前 3 次尝试使用软重启参数，后续尝试改用硬重启参数。
FLASH_SOFT_REBOOT_ATTEMPTS = 3


def profile_for_architecture(architecture: Architecture) -> FlashToolProfile:
    """返回架构对应的烧写工具 profile；未知架构显式拒绝。"""
    profile = _PROFILES.get(architecture)
    if profile is None:
        raise ArchitectureMismatchError(
            f"no flash tool profile for architecture {architecture.value}",
            stage="flash_tool",
        )
    return profile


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
        return BOARD_SPECS[self.board_id].item

    @property
    def remote_bin_name(self) -> str:
        return BOARD_SPECS[self.board_id].remote_bin


@dataclass(frozen=True, slots=True)
class FlashOutputVerdict:
    """一次 ``flash.py`` 输出的解析与判定结果。

    与 ``BoardFlashResult`` 分开，便于只凭 stdout/stderr 回放判定。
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
    #: 实际执行 ``flash.py`` 的次数（含首次尝试）。
    attempts: int = 1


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
    """在控制器上调用 ``flash.py``；单板失败后按 ``driver_retry`` 重新执行。"""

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
        unsupported = [board.board_id for board in boards if board.board_id not in BOARD_SPECS]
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

        try:
            profile = profile_for_architecture(context.device.architecture)
        except ArchitectureMismatchError as exc:
            return FlashSession(
                boards=(),
                failure_step="check_architecture",
                error_code=exc.code,
                reason=str(exc),
            )

        if _needs_motor_gate(boards):
            # 断使能只是关节（Servo，板号 1-7）烧写的前置条件；末端/安全/
            # 电源板不需要断开电机，不读取也不阻断。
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

        io_text = self._resolve_io_version(boards, io_version, profile)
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
            steps.append(self._upload_tool(device, context, profile))
            steps.append(self._extract_tool(device, context, profile))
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
                steps.append(self._upload_bin(device, context, board, profile))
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
            result = self._flash_one(device, context, board, io_text, profile)
            elapsed = time.monotonic() - board_started
            results.append(result)
            if result.succeeded:
                board_log.info(
                    "board %d flashed in %.1fs (attempts=%d)",
                    board.board_id,
                    elapsed,
                    result.attempts,
                )
            else:
                board_log.warning(
                    "board %d failed in %.1fs after %d attempt(s): %s",
                    board.board_id,
                    elapsed,
                    result.attempts,
                    result.reason or "no detail",
                )
                # 任一板失败立即停止，不继续后续板卡。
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

        使能状态下烧写会以 ``ALL_SUCCEED_FLAG:F`` 失败。这里在上传任何文件
        之前阻断，避免控制器停在“驱动已切换、服务已停止”的现场；状态读不到
        时同样阻断，不能把“未知”当成“断使能”。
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

    def _upload_tool(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        profile: FlashToolProfile,
    ) -> InstallStep:
        """上传并本地校验烧写工具归档。"""
        archive = Path(context.flash_tool_dir) / profile.archive_name
        _validate_archive(archive, profile.required_members)
        remote = f"{REMOTE_HOME}/{REMOTE_ARCHIVE_NAME}"
        device.upload_file(archive, remote, timeout_s=context.transfer_timeout_s)
        return InstallStep(name="upload_flash_tool", message=archive.name)

    def _extract_tool(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        profile: FlashToolProfile,
    ) -> InstallStep:
        """删除旧目录并解压到 ``/home/uf``。

        显式加 ``-C /home/uf``，不依赖 SSH 会话的默认工作目录。
        """
        _require_ok(
            device,
            f"rm -rf {profile.remote_tool_dir}",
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
            f"test -f {profile.remote_flash_script}",
            context,
            step="extract_flash_tool",
            stage="extract_flash_tool",
        )
        return InstallStep(name="extract_flash_tool", message=profile.remote_tool_dir)

    def _upload_bin(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        board: BoardRequest,
        profile: FlashToolProfile,
    ) -> InstallStep:
        path = Path(board.package.path)
        if not path.is_file():
            raise ResourceValidationError(
                f"driver package does not exist: {path}",
                stage="upload_bin",
            )
        device.upload_file(
            path,
            f"{profile.remote_tool_dir}/{board.remote_bin_name}",
            timeout_s=context.transfer_timeout_s,
        )
        return InstallStep(name=f"upload_bin_{board.board_id}", message=board.remote_bin_name)

    def _flash_one(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        board: BoardRequest,
        io_text: str | None,
        profile: FlashToolProfile,
    ) -> BoardFlashResult:
        """执行 ``flash.py``，失败后按 ``driver_retry`` 重新执行整个命令。

        与旧生产工具一致：每次重试都是重新调用控制器端 ``flash.py``，
        不复用串口会话，也不在客户端自行发送字符 ``M``。首次尝试加最多
        ``context.driver_retry`` 次重试，总尝试次数为 ``driver_retry + 1``。
        """
        total_attempts = max(1, context.driver_retry + 1)
        board_log = self._reporter.for_device(
            str(getattr(device, "ip", "-")),
            board.item.value,
        )
        result: RemoteCommandResult | None = None
        verdict: FlashOutputVerdict | None = None
        for attempt_index in range(total_attempts):
            attempt_number = attempt_index + 1
            hard_reboot = attempt_index >= FLASH_SOFT_REBOOT_ATTEMPTS
            command = self._build_command(
                context,
                board,
                io_text,
                profile,
                attempt_index=attempt_index,
            )
            board_log.info(
                "board %d attempt %d/%d (reboot_mode=%s)",
                board.board_id,
                attempt_number,
                total_attempts,
                "hard" if hard_reboot else "soft",
            )
            result = device.execute_command(
                command,
                timeout_s=context.command_timeout_s,
                sudo=profile.run_with_sudo,
            )
            verdict = evaluate_flash_output(result)
            if verdict.succeeded:
                return BoardFlashResult(
                    board_id=board.board_id,
                    item=board.item,
                    succeeded=True,
                    exit_status=result.exit_status,
                    flag=verdict.flag,
                    output_tail=_tail(result),
                    attempts=attempt_number,
                )
            if attempt_number < total_attempts:
                board_log.warning(
                    "board %d attempt %d/%d failed: %s; rerunning flash.py",
                    board.board_id,
                    attempt_number,
                    total_attempts,
                    verdict.reason or "no detail",
                )

        assert result is not None and verdict is not None
        return BoardFlashResult(
            board_id=board.board_id,
            item=board.item,
            succeeded=False,
            exit_status=result.exit_status,
            flag=verdict.flag,
            failure_step="flash",
            error_code=verdict.error_code,
            reason=verdict.reason,
            output_tail=_tail(result),
            attempts=total_attempts,
        )

    @staticmethod
    def _build_command(
        context: UpgradeContext,
        board: BoardRequest,
        io_text: str | None,
        profile: FlashToolProfile,
        *,
        attempt_index: int = 0,
    ) -> str:
        """拼出 ``flash.py`` 命令行。

        第 3 个参数按旧生产工具策略：前 ``FLASH_SOFT_REBOOT_ATTEMPTS`` 次
        使用软重启参数 ``0``，之后改用硬重启参数 ``1``。ARM 的
        ``io_version`` 是第 5 个可选参数，``flash.py`` 只在板号 9 时读取它；
        没有可靠值时**省略**该参数。x86 工具按旧生产工具固定追加第 5 个
        参数，不读取 ``io_version``。
        """
        reboot_arg = (
            FLASH_ARG_HARD_REBOOT
            if attempt_index >= FLASH_SOFT_REBOOT_ATTEMPTS
            else FLASH_ARG_SOFT_RESET
        )
        parts = [
            "python3",
            profile.remote_flash_script,
            str(context.device.axis_count),
            str(board.board_id),
            str(reboot_arg),
            str(FLASH_ARG_HARD_REBOOT_TIMES),
        ]
        if profile.fixed_extra_arg is not None:
            parts.append(profile.fixed_extra_arg)
        elif io_text is not None:
            parts.append(io_text)
        return " ".join(parts)

    @staticmethod
    def _resolve_io_version(
        boards: list[BoardRequest],
        io_version: object,
        profile: FlashToolProfile,
    ) -> str | _InvalidIoVersion | None:
        """决定是否向 ``flash.py`` 传 ``io_version``。

        ARM 路径只有包含 9 号板时才需要它，且必须可解析（``'*.*.*'`` 不可
        解析）；x86 工具不使用该参数，始终返回 ``None``。
        """
        if not profile.board9_requires_io_version:
            return None
        needs_io = any(BOARD_SPECS[board.board_id].needs_io_version for board in boards)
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

    要求至少出现一次，且所有出现位置的值一致为 ``T``；出现矛盾值即视为失败。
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

    退出码必须为 0；``ALL_SUCCEED_FLAG:T`` 必须存在、唯一且不为 ``F``；
    不能出现 ``SINGLE_SUCCEED_FLAG:F,<id>``。退出码 0 不代表成功：
    ``flash.py`` 失败路径同样返回 0，只输出 ``ALL_SUCCEED_FLAG:F``。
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


def _validate_archive(
    archive: Path,
    required_members: tuple[str, ...] = REQUIRED_ARCHIVE_MEMBERS,
) -> None:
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
    missing = [name for name in required_members if name not in names]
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
    "FLASH_TOOL_ARCHIVES",
    "REMOTE_FLASH_SCRIPT",
    "REMOTE_TOOL_DIR",
    "REQUIRED_ARCHIVE_MEMBERS",
    "SINGLE_SUCCEED_MARKER",
    "BoardFlashResult",
    "BoardRequest",
    "ControllerFlashTool",
    "FlagState",
    "FlashOutputVerdict",
    "FlashSession",
    "FlashToolProfile",
    "evaluate_flash_output",
    "parse_all_succeed_flag",
    "parse_single_succeed_flags",
    "profile_for_architecture",
]
