"""Studio 服务进程的停止、启动与版本恢复轮询。

控制控制器上的 Studio 服务进程，不负责离线包安装、备份或回滚，也不重启
控制器。接口只接收超时与版本读取回调，不要求调用方构造完整安装上下文。
成功与失败都返回带稳定错误码的结构化结果；配置非法仍在写操作前抛出
``ConfigurationError``。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.exceptions import (
    ConfigurationError,
    RemoteCommandError,
    UpgradeError,
)
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.upgrade import InstallStep
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.upgrades.studio.layout import REMOTE_START_LOG, REMOTE_START_SCRIPT

#: 重启 Studio 服务后等待 WebSocket 恢复的默认时限（秒）。
#: 现场控制器上 xarmdaemon 启动、拉起 xarmcore 到首次可读版本实测约需 45～54s；
#: 实际更新后第一次重启耗时较长
STUDIO_RESTART_TIMEOUT_S = 90.0
#: 等待 Studio 服务恢复的轮询间隔（秒）。
STUDIO_RESTART_POLL_S = 1.0

#: 需要停止的 Studio 相关进程名；按顺序逐个下发停止命令。
STUDIO_PROCESS_NAMES = ("xarmdaemon", "xarmcore", "xarmparam", "xarm_jedi")


@dataclass(frozen=True, slots=True)
class StudioStopResult:
    """Studio 进程停止结果；``confirmed`` 表示所有进程名都已下发命令。"""

    not_confirmed: tuple[str, ...] = ()

    @property
    def confirmed(self) -> bool:
        return not self.not_confirmed

    @property
    def message(self) -> str:
        if self.confirmed:
            return "stopped"
        return f"not confirmed: {','.join(self.not_confirmed)}"


@dataclass(frozen=True, slots=True)
class StudioStartResult:
    """仅启动 Studio 服务进程并核验版本可读的结果；不停止进程、不重启控制器。"""

    steps: tuple[InstallStep, ...]
    version: Version | None = None
    start_pid: str | None = None
    read_attempts: int = 0
    waited_s: float = 0.0
    failure_step: str | None = None
    error_code: ErrorCode | None = None
    reason: str | None = None

    @property
    def succeeded(self) -> bool:
        return (
            bool(self.steps)
            and all(step.succeeded for step in self.steps)
            and self.failure_step is None
            and self.error_code is None
        )


@dataclass(frozen=True, slots=True)
class StudioRestartResult:
    """Studio 服务停止并重新启动的结果；不重启控制器。

    失败时 ``failure_step`` 与 ``error_code`` 给出稳定状态，``reason`` 给出
    可读原因；``steps`` 只作为进度明细，不承载失败分类协议。
    """

    steps: tuple[InstallStep, ...]
    version_before: Version | None = None
    version_after: Version | None = None
    expected_version: Version | None = None
    start_pid: str | None = None
    stop_message: str | None = None
    read_attempts: int = 0
    waited_s: float = 0.0
    failure_step: str | None = None
    error_code: ErrorCode | None = None
    reason: str | None = None

    @property
    def succeeded(self) -> bool:
        return (
            bool(self.steps)
            and all(step.succeeded for step in self.steps)
            and self.failure_step is None
            and self.error_code is None
        )

    @property
    def version_matched(self) -> bool:
        """重启后版本是否符合预期。

        提供 ``expected_version`` 时按目标版本比较（安装后校验）；否则比较
        重启前后版本是否一致（诊断重启）。任一侧缺失时为 ``False``。
        """
        if self.version_after is None:
            return False
        if self.expected_version is not None:
            return self.version_after.same_as(self.expected_version)
        return self.version_before is not None and self.version_after.same_as(self.version_before)


class StudioService:
    """控制 Studio 服务进程生命周期；不负责安装事务或控制器重启。"""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        restart_timeout_s: float = STUDIO_RESTART_TIMEOUT_S,
        restart_poll_s: float = STUDIO_RESTART_POLL_S,
    ) -> None:
        self._clock = clock
        self._sleep = sleep
        self._restart_timeout_s = restart_timeout_s
        self._restart_poll_s = restart_poll_s

    def stop(
        self,
        device: DeviceSession,
        *,
        command_timeout_s: float,
    ) -> StudioStopResult:
        """停止 Studio 相关进程。

        按 ``$11`` 字段做可执行文件名精确匹配，并排除 ``sh``/``bash``/
        ``awk``/``ps``/``grep``/``sudo``；每个进程名独立执行，单条失败不
        影响其余。目标进程本来就不存在时 ``kill`` 返回非零属正常，不计为
        失败，只记录“未能确认”的进程名。
        """
        not_confirmed: list[str] = []
        for name in STUDIO_PROCESS_NAMES:
            # 用 ``awk -v`` 传进程名，避免把名字拼进正则时产生转义问题。
            command = (
                'ps -aux | awk -v n="$NAME" \''
                "$11 !~ /(^|\\/)(sh|bash|awk|ps|grep|sudo)$/ && "
                '($11 ~ ("(^|/)" n "([.]py)?$") || $0 ~ (n "[.]py")) '
                "{ print $2 }' "
                '| while read -r pid; do kill -9 "$pid" 2>/dev/null || true; done; exit 0'
            )
            try:
                device.execute_command(
                    f"NAME={name}; {command}",
                    timeout_s=command_timeout_s,
                    sudo=True,
                )
            except RemoteCommandError:
                not_confirmed.append(name)
        return StudioStopResult(not_confirmed=tuple(not_confirmed))

    def start(
        self,
        device: DeviceSession,
        *,
        command_timeout_s: float,
        studio_version_reader: Callable[[], Version],
    ) -> StudioStartResult:
        """仅启动 Studio 服务进程，并轮询版本确认启动成功。

        先确认 ``xarm_studio_start.sh`` 存在，再后台执行启动脚本；不调用
        ``stop()``、不比较版本、不停止现有进程，也不重启控制器。启动命令
        成功发出后轮询 ``get_studio_info``，仅在能读到版本时判定成功。
        """
        if self._restart_timeout_s <= 0 or self._restart_poll_s <= 0:
            raise ConfigurationError(
                "Studio restart timeout and poll interval must be positive",
                stage="studio-restart",
            )
        steps: list[InstallStep] = []
        check = self._check_start_script(device, command_timeout_s=command_timeout_s)
        steps.append(check)
        if not check.succeeded:
            return StudioStartResult(
                steps=tuple(steps),
                failure_step="check_start_script",
                error_code=ErrorCode.STUDIO_START_SCRIPT_MISSING,
                reason=check.message,
            )

        start_step, pid = self._start_studio(device, command_timeout_s=command_timeout_s)
        steps.append(start_step)
        if not start_step.succeeded:
            return StudioStartResult(
                steps=tuple(steps),
                start_pid=pid,
                failure_step="start_studio",
                error_code=ErrorCode.STUDIO_START_COMMAND_FAILED,
                reason=start_step.message,
            )

        version, attempts, waited_s, last_error = self._poll_studio_version(studio_version_reader)
        if version is None:
            detail = f"last error: {last_error}" if last_error else "no readable version"
            message = (
                f"Studio did not answer get_studio_info within "
                f"{self._restart_timeout_s:.1f}s ({detail})"
            )
            steps.append(InstallStep(name="wait_studio", succeeded=False, message=message))
            return StudioStartResult(
                steps=tuple(steps),
                start_pid=pid,
                read_attempts=attempts,
                waited_s=waited_s,
                failure_step="wait_studio",
                error_code=ErrorCode.STUDIO_NOT_READY,
                reason=message,
            )

        steps.append(InstallStep(name="wait_studio", message=version.normalized))
        steps.append(InstallStep(name="verify_studio_started", message=version.normalized))
        return StudioStartResult(
            steps=tuple(steps),
            version=version,
            start_pid=pid,
            read_attempts=attempts,
            waited_s=waited_s,
        )

    def restart(
        self,
        device: DeviceSession,
        *,
        command_timeout_s: float,
        studio_version_reader: Callable[[], Version],
        expected_version: Version | None = None,
    ) -> StudioRestartResult:
        """停止并重新启动 Studio 服务进程；不重启控制器。

        先确认 ``xarm_studio_start.sh`` 存在；未提供 ``expected_version`` 时
        （诊断重启）先读取当前版本，再调用 ``stop()``，启动后核对版本与
        停止前一致。提供 ``expected_version`` 时（安装后校验）跳过重启前读取，
        启动后核对版本等于该目标版本；不一致使用
        ``STUDIO_UPDATE_VERIFICATION_FAILED`` 与
        ``failure_step="verify_studio_version"``。启动使用安装包部署的启动
        脚本并后台执行，随后轮询 ``get_studio_info`` 直到可读或超时。
        """
        if self._restart_timeout_s <= 0 or self._restart_poll_s <= 0:
            raise ConfigurationError(
                "Studio restart timeout and poll interval must be positive",
                stage="studio-restart",
            )
        steps: list[InstallStep] = []
        check = self._check_start_script(device, command_timeout_s=command_timeout_s)
        steps.append(check)
        if not check.succeeded:
            return StudioRestartResult(
                steps=tuple(steps),
                expected_version=expected_version,
                failure_step="check_start_script",
                error_code=ErrorCode.STUDIO_START_SCRIPT_MISSING,
                reason=check.message,
            )

        version_before: Version | None = None
        if expected_version is None:
            try:
                version_before = studio_version_reader()
            except (UpgradeError, OSError) as exc:
                message = f"cannot read the Studio version before restarting: {exc}"
                steps.append(
                    InstallStep(
                        name="read_studio_version",
                        succeeded=False,
                        message=message,
                    )
                )
                return StudioRestartResult(
                    steps=tuple(steps),
                    failure_step="read_studio_version",
                    error_code=ErrorCode.STUDIO_VERSION_READ_FAILED,
                    reason=message,
                )

        stop_result = self.stop(device, command_timeout_s=command_timeout_s)
        if not stop_result.confirmed:
            steps.append(
                InstallStep(
                    name="stop_studio",
                    succeeded=False,
                    message=stop_result.message,
                )
            )
            return StudioRestartResult(
                steps=tuple(steps),
                version_before=version_before,
                expected_version=expected_version,
                stop_message=stop_result.message,
                failure_step="stop_studio",
                error_code=ErrorCode.STUDIO_STOP_NOT_CONFIRMED,
                reason=stop_result.message,
            )
        steps.append(InstallStep(name="stop_studio", message=stop_result.message))

        start_step, pid = self._start_studio(device, command_timeout_s=command_timeout_s)
        steps.append(start_step)
        if not start_step.succeeded:
            return StudioRestartResult(
                steps=tuple(steps),
                version_before=version_before,
                expected_version=expected_version,
                start_pid=pid,
                stop_message=stop_result.message,
                failure_step="start_studio",
                error_code=ErrorCode.STUDIO_START_COMMAND_FAILED,
                reason=start_step.message,
            )

        version_after, attempts, waited_s, last_error = self._poll_studio_version(
            studio_version_reader
        )
        if version_after is None:
            detail = f"last error: {last_error}" if last_error else "no readable version"
            message = (
                f"Studio did not answer get_studio_info within "
                f"{self._restart_timeout_s:.1f}s ({detail})"
            )
            steps.append(InstallStep(name="wait_studio", succeeded=False, message=message))
            return StudioRestartResult(
                steps=tuple(steps),
                version_before=version_before,
                expected_version=expected_version,
                start_pid=pid,
                stop_message=stop_result.message,
                read_attempts=attempts,
                waited_s=waited_s,
                failure_step="wait_studio",
                error_code=ErrorCode.STUDIO_NOT_READY,
                reason=message,
            )

        steps.append(InstallStep(name="wait_studio", message=version_after.normalized))
        if expected_version is not None:
            if not version_after.same_as(expected_version):
                message = (
                    f"Studio version is {version_after.normalized} after restarting the service, "
                    f"expected {expected_version.normalized}"
                )
                steps.append(
                    InstallStep(
                        name="verify_studio_version",
                        succeeded=False,
                        message=message,
                    )
                )
                return StudioRestartResult(
                    steps=tuple(steps),
                    version_before=version_before,
                    version_after=version_after,
                    expected_version=expected_version,
                    start_pid=pid,
                    stop_message=stop_result.message,
                    read_attempts=attempts,
                    waited_s=waited_s,
                    failure_step="verify_studio_version",
                    error_code=ErrorCode.STUDIO_UPDATE_VERIFICATION_FAILED,
                    reason=message,
                )
        else:
            assert version_before is not None  # 无 expected_version 时已在 stop 前读取
            if not version_after.same_as(version_before):
                message = (
                    f"Studio version changed from {version_before.normalized} "
                    f"to {version_after.normalized} after restarting the service"
                )
                steps.append(
                    InstallStep(
                        name="verify_studio_version",
                        succeeded=False,
                        message=message,
                    )
                )
                return StudioRestartResult(
                    steps=tuple(steps),
                    version_before=version_before,
                    version_after=version_after,
                    start_pid=pid,
                    stop_message=stop_result.message,
                    read_attempts=attempts,
                    waited_s=waited_s,
                    failure_step="verify_studio_version",
                    error_code=ErrorCode.STUDIO_VERSION_CHANGED,
                    reason=message,
                )

        steps.append(InstallStep(name="verify_studio_version", message=version_after.normalized))
        return StudioRestartResult(
            steps=tuple(steps),
            version_before=version_before,
            version_after=version_after,
            expected_version=expected_version,
            start_pid=pid,
            stop_message=stop_result.message,
            read_attempts=attempts,
            waited_s=waited_s,
        )

    def _check_start_script(
        self,
        device: DeviceSession,
        *,
        command_timeout_s: float,
    ) -> InstallStep:
        """检查 Studio 启动脚本是否存在；缺失时不得先停止 Studio。"""
        result = device.execute_command(
            f"test -f {REMOTE_START_SCRIPT} && echo present || echo absent",
            timeout_s=command_timeout_s,
        )
        if result.succeeded and "present" in result.stdout.split():
            return InstallStep(name="check_start_script", message=REMOTE_START_SCRIPT)
        return InstallStep(
            name="check_start_script",
            exit_status=result.exit_status,
            succeeded=False,
            message=f"{REMOTE_START_SCRIPT} is missing or unreadable: {_preview(result)}",
        )

    def _start_studio(
        self,
        device: DeviceSession,
        *,
        command_timeout_s: float,
    ) -> tuple[InstallStep, str | None]:
        """后台执行已部署的 Studio 启动脚本，返回步骤与标准输出中的 PID。"""
        command = f"nohup sh {REMOTE_START_SCRIPT} >{REMOTE_START_LOG} 2>&1 </dev/null & echo $!"
        result = device.execute_command(
            command,
            timeout_s=command_timeout_s,
            sudo=True,
        )
        pid = result.stdout.strip() or None
        if not result.succeeded:
            return (
                InstallStep(
                    name="start_studio",
                    exit_status=result.exit_status,
                    succeeded=False,
                    message=_preview(result),
                ),
                None,
            )
        return (
            InstallStep(
                name="start_studio",
                exit_status=result.exit_status,
                message=f"pid={pid}" if pid else f"log={REMOTE_START_LOG}",
            ),
            pid,
        )

    def _poll_studio_version(
        self,
        studio_version_reader: Callable[[], Version],
    ) -> tuple[Version | None, int, float, str | None]:
        """轮询 Studio 版本直到可读或超时；返回版本、次数、耗时与最后错误。"""
        started = self._clock()
        attempts = 0
        last_error: str | None = None
        while True:
            attempts += 1
            try:
                return studio_version_reader(), attempts, self._clock() - started, None
            except (UpgradeError, OSError) as exc:
                last_error = str(exc)
            elapsed = self._clock() - started
            if elapsed >= self._restart_timeout_s:
                return None, attempts, elapsed, last_error
            self._sleep(min(self._restart_poll_s, self._restart_timeout_s - elapsed))


def _preview(result: RemoteCommandResult) -> str:
    """截断输出预览，避免日志过长。"""
    text = (result.stderr or result.stdout).strip()
    return text[:400] if text else "<no output>"


__all__ = [
    "STUDIO_PROCESS_NAMES",
    "STUDIO_RESTART_POLL_S",
    "STUDIO_RESTART_TIMEOUT_S",
    "StudioRestartResult",
    "StudioService",
    "StudioStartResult",
    "StudioStopResult",
]
