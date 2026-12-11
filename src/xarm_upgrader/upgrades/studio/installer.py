"""xArm Studio 离线安装、备份与回滚。

移植自 ``xarm_new_product_tool`` 的 ``remote_cmd.py:38-113``（安装脚本）、
``406-520``（``install_offline`` 主流程）与 ``358-403``（关键文件大小），
并修复旧项目缺陷：

1. **回滚命令缺逗号**：旧代码把三条 ``sudo ...`` 拼成一条字符串，实际执行
   的是 ``sudo rm -rf <software> sudo mv ...``，新 ``software`` 与备份会被
   一起删掉。这里逐条执行并逐步检查。
2. **备份返回值未检查**：``chown`` / ``rm`` / ``mv`` 任一失败立即中止。
3. **大小比对被注释**：恢复"远端大小 == 包内大小"的校验。
4. **备份清理时机**：成功后保留 ``software-bak``，由编排层在重启复检通过后
   调用 ``after_verification()``；失败立即回滚。
5. **``echo '<脚本>' > file``**：改为脚本经 SFTP 上传。
6. ``json.loads(data, encoding=...)`` 在 Python 3.9+ 报错，改用 ``json.loads``。

另外一处**有意偏离生产工具**：进程清理改为按可执行文件路径前缀匹配，
避免 ``pkill -f`` 匹配到自身。残留 ``software-bak`` 不阻断安装（生产
工具安装前直接删除）；成功路径仍会在重启复检通过后统一清理。

安装脚本逐字移植（``remote_cmd.py:38-113``）：外层解到 ``/tmp``，内层
``/tmp/linux/xarm.tar.gz`` 解到 ``/tmp/linux``，再把 ``/tmp/linux/xarm/*``
逐项移入 ``$2``；``config`` 目录按文件覆盖。
"""

from __future__ import annotations

import json
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from xarm_upgrader.application.progress import (
    DEFAULT_PROGRESS_REPORTER,
    ProgressLogger,
    ProgressReporter,
)
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import (
    RemoteCommandError,
    ResourceValidationError,
    TransferError,
    UpgradeError,
)
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, InstallStep, UpgradeContext
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.infrastructure.ssh.output import OUTPUT_TAIL_LINES, collect_output_tail
from xarm_upgrader.upgrades.base import BaseUpgrader
from xarm_upgrader.upgrades.studio.layout import (
    KEY_FILES,
    REMOTE_BACKUP_DIR,
    REMOTE_LOG_PATH,
    REMOTE_RELEASE_CONFIG,
    REMOTE_ROOT,
    REMOTE_SCRIPT_PATH,
    REMOTE_SOFTWARE_DIR,
    REMOTE_UPLOAD_DIR,
)
from xarm_upgrader.upgrades.studio.package import StudioPackageInfo, read_package_info
from xarm_upgrader.upgrades.studio.script import INSTALL_SCRIPT


class StudioInstaller:
    """在控制器上安装 Studio 离线包；不负责重启，安装阶段也不清理备份。

    对外只有两个事务边界：``install()`` 与复检后的 ``after_verification()``。
    其余远端布局与关键文件清单由 ``studio.layout`` 统一提供。
    """

    def __init__(
        self,
        *,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._reporter = reporter

    def _log(self, device: DeviceSession) -> ProgressLogger:
        """当前设备的 studio 模块日志；不依赖全局 logger。"""
        return self._reporter.for_device(str(getattr(device, "ip", "-")), "studio")

    def install(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package: Package,
    ) -> InstallReport:
        """执行结构校验、备份、安装、关键文件校验与配置写回。

        成功时保留 ``software-bak``，等编排层复检通过后再清理；失败时立即
        回滚，回滚本身失败返回 ``STUDIO_ROLLBACK_FAILED``。
        """
        started = datetime.now(timezone.utc)
        steps: list[InstallStep] = []
        package_path = Path(package.path)
        studio_log = self._log(device)

        try:
            package_info = _package_info(package, package_path)
        except ResourceValidationError as exc:
            return _failed(
                started,
                package_path,
                steps,
                step="inspect_package",
                reason=str(exc),
                error_code=exc.code,
            )
        if package_info.version != package.version.normalized:
            return _failed(
                started,
                package_path,
                steps,
                step="check_package",
                reason=(
                    "package inner version does not match the planned version: "
                    f"package={package_info.version}, planned={package.version.normalized}"
                ),
                error_code=ErrorCode.STUDIO_INSTALL_FAILED,
            )
        steps.append(InstallStep(name="inspect_package", message=package_info.version))

        if context.dry_run:
            return InstallReport(
                item=UpgradeItemType.STUDIO,
                started_at=started,
                finished_at=datetime.now(timezone.utc),
                package_path=package_path,
                package_sha256=package.sha256,
                steps=tuple(steps),
                version_before=context.versions.studio,
                warnings=("dry run: no upload, backup, or install command was executed",),
            )

        remote_package = f"{REMOTE_UPLOAD_DIR}/{package_path.name}"
        try:
            steps.append(self._ensure_no_stale_backup(device, context))
        except RemoteCommandError as exc:
            # 无法确认远端状态时尚未做任何安装写操作，直接失败，不回滚也不上传。
            return _failed(
                started,
                package_path,
                steps,
                step="check_backup",
                reason=str(exc),
                error_code=exc.code,
            )

        # install 脚本会把包内 config/* 覆盖到现场，其中 release_config.json 已知
        # 语法损坏。先留存现场原文件，供写回时兜底。
        previous_config = self._read_release_config(device, context)

        # 只有 backup_software 成功后 ``software`` 才被移走；在此之前失败绝不能
        # 回滚，否则会 ``rm -rf`` 删掉仍在使用的现场目录。
        backup_created = False
        config_step: InstallStep | None = None
        output_tail: tuple[str, ...] = ()
        install_attempted = False
        try:
            studio_log.info("stopping Studio processes")
            steps.append(self._stop_studio(device, context))
            studio_log.info(
                "uploading package %.1f MB", package_path.stat().st_size / (1024 * 1024)
            )
            upload_started = time.monotonic()
            steps.append(self._upload_package(device, context, package_path, remote_package))
            studio_log.info("package uploaded in %.1fs", time.monotonic() - upload_started)
            studio_log.info("backing up the current software directory")
            steps.append(self._backup_software(device, context))
            backup_created = True
            studio_log.info("running the Studio install script")
            steps.append(self._upload_script(device, context))
            install_attempted = True
            result = self._run_install(device, context, remote_package)
            steps.append(
                InstallStep(
                    name="run_install",
                    exit_status=result.exit_status,
                    message=REMOTE_LOG_PATH,
                )
            )
            output_tail = collect_output_tail(
                result.stdout,
                result.stderr,
                self._read_remote_log(device, context),
            )
            if not result.succeeded:
                raise RemoteCommandError(
                    f"studio install script failed with exit status {result.exit_status}: "
                    f"{_preview(result)}",
                    stage="run_install",
                )
            studio_log.info("install script finished; verifying key files")
            steps.append(self._verify_key_files(device, context, package_info))
            studio_log.info("key files verified; writing release_config.json")
            config_step = self._write_release_config(
                device, context, package_info.version, previous_config
            )
            steps.append(config_step)
        except (RemoteCommandError, TransferError, ResourceValidationError) as exc:
            if install_attempted and not output_tail:
                output_tail = collect_output_tail(self._read_remote_log(device, context))
            if backup_created:
                studio_log.warning("install failed; rolling back: %s", exc)
                rollback_step = self._rollback(device, context)
                if rollback_step.succeeded:
                    studio_log.info(
                        "rollback completed; the previous software directory was restored"
                    )
                else:
                    # 模块失败用 WARNING；原因会进入安装报告，并由批次层的
                    # 唯一设备级 ERROR 汇总输出。
                    studio_log.warning("rollback failed: %s", rollback_step.message or "no detail")
            else:
                rollback_step = InstallStep(
                    name="rollback",
                    message="skipped: the installed software directory was never moved",
                )
            steps.append(rollback_step)
            return _install_failure(
                started,
                package_path,
                package,
                context,
                steps,
                exc=exc,
                rollback_failed=backup_created and not rollback_step.succeeded,
                output_tail=output_tail,
            )
        finally:
            self._cleanup_remote_artifacts(device, context, remote_package)

        warnings = [
            "studio version is confirmed only after the controller reboots",
            f"backup directory {REMOTE_BACKUP_DIR} is kept until the post-reboot "
            "verification passes",
        ]
        if config_step is not None and not config_step.succeeded:
            warnings.append(
                f"release_config.json was not updated: {config_step.message or 'unknown reason'}"
            )
        studio_log.info(
            "Studio %s files installed; a controller reboot is required to activate them",
            package_info.version,
        )
        return InstallReport(
            item=UpgradeItemType.STUDIO,
            started_at=started,
            finished_at=datetime.now(timezone.utc),
            package_path=package_path,
            package_sha256=package.sha256,
            steps=tuple(steps),
            version_before=context.versions.studio,
            requires_reboot_verification=True,
            warnings=tuple(warnings),
            output_tail=output_tail,
        )

    def after_verification(
        self,
        device: DeviceSession,
        context: UpgradeContext,
    ) -> tuple[InstallStep, ...]:
        """复检通过后删除 ``software-bak``；这是安装事务的收尾步骤。

        只应在重启复检确认新版本真的启动成功后调用。安装阶段不触碰备份，
        否则失败时失去唯一回滚点。
        """
        result = device.execute_command(
            f"rm -rf {REMOTE_BACKUP_DIR}",
            timeout_s=context.command_timeout_s,
            sudo=True,
        )
        if not result.succeeded:
            return (
                InstallStep(
                    name="cleanup_backup",
                    exit_status=result.exit_status,
                    succeeded=False,
                    message=_preview(result),
                ),
            )
        return (InstallStep(name="cleanup_backup", exit_status=result.exit_status),)

    def _ensure_no_stale_backup(
        self,
        device: DeviceSession,
        context: UpgradeContext,
    ) -> InstallStep:
        """检测上一轮遗留的 ``software-bak``；只记录，不阻断安装。

        生产工具（``remote_cmd.py:423``）安装前无条件 ``rm -rf`` 旧备份。
        本工具保留旧目录并继续安装；成功路径仍会在重启复检通过后把整个
        ``software-bak`` 删除。若旧备份已存在，随后 ``mv software
        software-bak`` 会把本轮 ``software`` 移进旧备份目录；失败回滚时会
        恢复旧备份本身，而不是本轮刚移走的目录。
        """
        result = device.execute_command(
            f"test -e {REMOTE_BACKUP_DIR} && echo present || echo absent",
            timeout_s=context.command_timeout_s,
        )
        if not result.succeeded:
            raise RemoteCommandError(
                f"cannot inspect {REMOTE_BACKUP_DIR}: {_preview(result)}",
                stage="check_backup",
            )
        if "present" in result.stdout:
            self._log(device).warning(
                "stale %s exists; leaving it in place and continuing",
                REMOTE_BACKUP_DIR,
            )
            return InstallStep(name="check_backup", message="present")
        return InstallStep(name="check_backup", message="absent")

    def _stop_studio(self, device: DeviceSession, context: UpgradeContext) -> InstallStep:
        """停止 Studio 相关进程。

        移植生产工具（``studio.py:84-96``）的 ``ps -aux | grep <名字> | kill -9``，
        但修正两处会伤到自己的写法：

        * 生产用 ``grep <名字>``，会把 ``grep`` 自身和**执行该命令的 shell**
          （命令行里含名字）一起匹配进去；这里按 ``$11`` 字段做**可执行文件
          名精确匹配**，并显式排除 ``sh``/``bash``/``awk``/``ps``/``grep``/
          ``sudo``。
        * 生产把多个 ``kill`` 串在同一通道里，误杀自身会截断后续命令；这里按
          进程名逐个使用**独立命令**，单条失败不影响其余。

        非零退出码不算失败：目标进程本来就不存在时 ``kill`` 返回非零属正常，
        生产工具同样忽略该返回值；日志里只记录"未能确认"的进程名。
        """
        process_names = ("xarmdaemon", "xarmcore", "xarmparam", "xarm_jedi")
        not_confirmed: list[str] = []
        for name in process_names:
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
                    timeout_s=context.command_timeout_s,
                    sudo=True,
                )
            except RemoteCommandError:
                not_confirmed.append(name)
        message = "stopped" if not not_confirmed else f"not confirmed: {','.join(not_confirmed)}"
        return InstallStep(name="stop_studio", message=message)

    def _upload_package(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package_path: Path,
        remote_package: str,
    ) -> InstallStep:
        device.upload_file(
            package_path,
            remote_package,
            timeout_s=context.transfer_timeout_s,
        )
        return InstallStep(name="upload_package", message=package_path.name)

    def _backup_software(self, device: DeviceSession, context: UpgradeContext) -> InstallStep:
        """建立 ``software-bak`` 备份，逐步检查返回值。"""
        commands = (
            f"chown -R uf:uf {REMOTE_SOFTWARE_DIR}",
            f"mv {REMOTE_SOFTWARE_DIR} {REMOTE_BACKUP_DIR}",
        )
        exit_status = 0
        for command in commands:
            result = device.execute_command(
                command,
                timeout_s=context.command_timeout_s,
                sudo=True,
            )
            exit_status = result.exit_status
            if not result.succeeded:
                raise RemoteCommandError(
                    "cannot create the studio backup: "
                    f"{_preview(result)} (step: {command.split()[0]})",
                    stage="backup_software",
                )
        return InstallStep(name="backup_software", exit_status=exit_status)

    def _upload_script(self, device: DeviceSession, context: UpgradeContext) -> InstallStep:
        """经 SFTP 上传安装脚本并赋执行权限（不用 ``echo``）。"""
        with tempfile.TemporaryDirectory(prefix="xarm-studio-") as tmp_dir:
            local_script = Path(tmp_dir) / "install_studio.sh"
            local_script.write_text(INSTALL_SCRIPT, encoding="utf-8", newline="\n")
            device.upload_file(
                local_script,
                REMOTE_SCRIPT_PATH,
                timeout_s=context.transfer_timeout_s,
            )
        result = device.execute_command(
            f"chmod a+x {REMOTE_SCRIPT_PATH}",
            timeout_s=context.command_timeout_s,
        )
        if not result.succeeded:
            raise RemoteCommandError(
                f"chmod on the studio install script failed: {_preview(result)}",
                stage="upload_script",
            )
        return InstallStep(name="upload_script", message=REMOTE_SCRIPT_PATH)

    def _run_install(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        remote_package: str,
    ) -> RemoteCommandResult:
        """执行安装脚本；返回原始输出，由调用方判定退出码。"""
        return device.execute_command(
            f"{REMOTE_SCRIPT_PATH} {remote_package} {REMOTE_ROOT}",
            timeout_s=context.command_timeout_s,
        )

    def _read_remote_log(self, device: DeviceSession, context: UpgradeContext) -> str:
        """读取安装脚本写入的远端日志尾部；失败只记警告。"""
        try:
            result = device.execute_command(
                f"tail -n {OUTPUT_TAIL_LINES} {REMOTE_LOG_PATH}",
                timeout_s=context.command_timeout_s,
            )
        except UpgradeError as exc:
            self._log(device).warning("cannot read %s: %s", REMOTE_LOG_PATH, exc)
            return ""
        if not result.succeeded:
            detail = result.stderr.strip()[:200] or "no stderr"
            self._log(device).warning(
                "cannot read %s: exit status %s (%s)",
                REMOTE_LOG_PATH,
                result.exit_status,
                detail,
            )
            return ""
        return result.stdout

    def _verify_key_files(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package_info: StudioPackageInfo,
    ) -> InstallStep:
        """校验关键文件存在、非空，且大小等于包内大小。"""
        relative_paths = " ".join(relative for relative, _ in KEY_FILES.values())
        command = (
            f"cd {REMOTE_SOFTWARE_DIR} || exit 2; "
            f"for f in {relative_paths}; do "
            'if [ ! -f "$f" ]; then echo "missing:$f"; exit 3; fi; '
            'echo "$f $(wc -c < "$f")"; '
            "done"
        )
        result = device.execute_command(command, timeout_s=context.command_timeout_s)
        if not result.succeeded:
            raise ResourceValidationError(
                f"studio key files are missing or unreadable: {_preview(result)}",
                stage="verify_key_files",
            )
        remote_sizes = _parse_sizes(result.stdout)
        mismatches: list[str] = []
        for name, (relative, _) in KEY_FILES.items():
            expected = package_info.key_file_sizes.get(name)
            actual = remote_sizes.get(relative)
            if actual is None:
                mismatches.append(f"{relative}: not reported")
            elif expected is None:
                mismatches.append(f"{relative}: package size unknown")
            elif actual <= 0 or actual != expected:
                mismatches.append(f"{relative}: remote={actual}, package={expected}")
        if mismatches:
            raise ResourceValidationError(
                "studio key file size check failed: " + "; ".join(mismatches),
                stage="verify_key_files",
            )
        return InstallStep(name="verify_key_files", message=f"{len(KEY_FILES)} files verified")

    def _read_release_config(
        self,
        device: DeviceSession,
        context: UpgradeContext,
    ) -> dict[str, object] | None:
        """在安装前读取现场 ``release_config.json`` 作为写回基线。

        安装脚本会用包内 ``config/*`` 覆盖现场，而包内该文件是 2023 年的下载
        清单且 JSON 语法损坏（缺逗号）。若不先留存现场版本，安装后就再也读不到
        可用的基线。
        """
        result = device.execute_command(
            f"cat {REMOTE_RELEASE_CONFIG}",
            timeout_s=context.command_timeout_s,
        )
        if not result.succeeded:
            return None
        try:
            config = json.loads(result.stdout)
        except json.JSONDecodeError:
            return None
        return config if isinstance(config, dict) else None

    def _write_release_config(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        version: str,
        previous_config: dict[str, object] | None,
    ) -> InstallStep:
        """把顶层 ``version`` 写回 ``release_config.json``。

        基线优先使用安装前留存的现场配置；没有基线时，退回读取当前远端文件。
        两处都不可用（文件缺失或 JSON 损坏）时不覆盖，只记录失败步骤：Studio
        版本复检走 WebSocket ``get_studio_info``，不依赖该文件。
        """
        config = previous_config
        if config is None:
            config = self._read_release_config(device, context)
        if config is None:
            return InstallStep(
                name="write_release_config",
                succeeded=False,
                message=(
                    f"{REMOTE_RELEASE_CONFIG} is missing or not valid JSON; left untouched, "
                    "studio version is verified over the websocket instead"
                ),
            )
        config["version"] = version
        payload = json.dumps(config, ensure_ascii=False, indent=4, sort_keys=True) + "\n"
        with tempfile.TemporaryDirectory(prefix="xarm-studio-cfg-") as tmp_dir:
            local_copy = Path(tmp_dir) / "release_config.json"
            local_copy.write_text(payload, encoding="utf-8", newline="\n")
            device.upload_file(
                local_copy,
                REMOTE_RELEASE_CONFIG,
                timeout_s=context.transfer_timeout_s,
            )
        return InstallStep(name="write_release_config", message=f"version={version}")

    def _rollback(self, device: DeviceSession, context: UpgradeContext) -> InstallStep:
        """回滚到 ``software-bak``，逐条执行并检查退出码。

        旧代码（``remote_cmd.py:493-497``）三条命令缺逗号，被拼成一条，实际是
        ``sudo rm -rf <software> sudo mv ... sudo chown ...``，新 ``software``
        与备份会一起被删。
        """
        commands = (
            f"rm -rf {REMOTE_SOFTWARE_DIR}",
            f"mv {REMOTE_BACKUP_DIR} {REMOTE_SOFTWARE_DIR}",
            f"chown -R uf:uf {REMOTE_SOFTWARE_DIR}",
        )
        exit_status = 0
        for command in commands:
            try:
                result = device.execute_command(
                    command,
                    timeout_s=context.command_timeout_s,
                    sudo=True,
                )
            except RemoteCommandError as exc:
                return InstallStep(
                    name="rollback",
                    succeeded=False,
                    message=f"rollback aborted at {command.split()[0]}: {exc}",
                )
            exit_status = result.exit_status
            if not result.succeeded:
                return InstallStep(
                    name="rollback",
                    exit_status=exit_status,
                    succeeded=False,
                    message=(f"rollback failed at {command.split()[0]}: {_preview(result)}"),
                )
        return InstallStep(name="rollback", exit_status=exit_status)

    def _cleanup_remote_artifacts(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        remote_package: str,
    ) -> None:
        """尽力清理脚本与未消费的包；失败不覆盖安装结果。"""
        for command in (f"rm -f {REMOTE_SCRIPT_PATH}", f"rm -f {remote_package}"):
            try:
                device.execute_command(command, timeout_s=context.command_timeout_s)
            except RemoteCommandError:
                continue


def _parse_sizes(stdout: str) -> dict[str, int]:
    """解析 ``<relative path> <size>`` 输出；无法解析的行忽略。"""
    sizes: dict[str, int] = {}
    for line in stdout.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        relative, raw_size = parts
        try:
            sizes[relative] = int(raw_size)
        except ValueError:
            continue
    return sizes


def _package_info(package: Package, package_path: Path) -> StudioPackageInfo:
    """优先使用计划阶段已校验的元数据，避免安装时再次扫描归档。

    直接构造 ``Package``（测试、脚本）时没有 ``inspection``，此时回退到
    ``read_package_info``，保持安装器自己的最后一道结构校验。
    """
    inspection = package.inspection
    if inspection is not None and inspection.key_file_sizes:
        return StudioPackageInfo(
            version=inspection.declared_version.normalized,
            key_file_sizes=dict(inspection.key_file_sizes),
        )
    return read_package_info(package_path)


def _preview(result: RemoteCommandResult) -> str:
    """截断输出预览，避免日志过长。"""
    text = (result.stderr or result.stdout).strip()
    return text[:400] if text else "<no output>"


def _failed(
    started: datetime,
    package_path: Path,
    steps: list[InstallStep],
    *,
    step: str,
    reason: str,
    error_code: ErrorCode,
) -> InstallReport:
    """构造安装前失败报告。"""
    return InstallReport(
        item=UpgradeItemType.STUDIO,
        started_at=started,
        finished_at=datetime.now(timezone.utc),
        package_path=package_path,
        steps=tuple(steps),
        requires_reboot_verification=False,
        failure_step=step,
        error_code=error_code,
        reason=reason,
    )


def _install_failure(
    started: datetime,
    package_path: Path,
    package: Package,
    context: UpgradeContext,
    steps: list[InstallStep],
    *,
    exc: Exception,
    rollback_failed: bool,
    output_tail: tuple[str, ...] = (),
) -> InstallReport:
    """构造安装过程失败报告。"""
    reason = str(exc)
    if rollback_failed:
        reason = f"{reason}; rollback also failed, the controller may be in a half-installed state"
    return InstallReport(
        item=UpgradeItemType.STUDIO,
        started_at=started,
        finished_at=datetime.now(timezone.utc),
        package_path=package_path,
        package_sha256=package.sha256,
        steps=tuple(steps),
        version_before=context.versions.studio,
        requires_reboot_verification=False,
        failure_step=getattr(exc, "stage", None) or "install",
        error_code=(
            ErrorCode.STUDIO_ROLLBACK_FAILED
            if rollback_failed
            else getattr(exc, "code", ErrorCode.STUDIO_INSTALL_FAILED)
        ),
        reason=reason,
        output_tail=output_tail,
    )


class StudioUpgrader(BaseUpgrader):
    """安装 xArm Studio 离线包。

    外观层，把会话转交给 ``StudioInstaller``。安装器负责备份、回滚与关键
    文件校验；升级器与安装器都不重启控制器，也不在安装阶段清理
    ``software-bak``——备份必须在重启复检通过后由编排层通过
    ``cleanup_after_verification()`` 调用安装器的 ``after_verification()``
    清理。
    """

    item = UpgradeItemType.STUDIO

    def __init__(
        self,
        installer: StudioInstaller | None = None,
        *,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._installer = installer or StudioInstaller(reporter=reporter)

    def install(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package: Package,
    ) -> InstallReport:
        return self._installer.install(device, context, package)

    def cleanup_after_verification(
        self,
        device: DeviceSession,
        context: UpgradeContext,
    ) -> tuple[InstallStep, ...]:
        """重启复检通过后删除 ``software-bak``。

        安装阶段**不**清理：备份是失败时唯一的回滚点，必须保留到确认新版本
        真的启动成功。若清理失败，备份会残留，下一次 Studio 安装不再阻断，
        而是保留提示后继续；本次复检通过后仍会统一删除 ``software-bak``。
        """
        return self._installer.after_verification(device, context)


__all__ = [
    "INSTALL_SCRIPT",
    "REMOTE_BACKUP_DIR",
    "REMOTE_LOG_PATH",
    "REMOTE_RELEASE_CONFIG",
    "REMOTE_SCRIPT_PATH",
    "REMOTE_SOFTWARE_DIR",
    "StudioInstaller",
    "StudioUpgrader",
]
