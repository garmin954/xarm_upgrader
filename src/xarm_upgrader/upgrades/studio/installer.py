"""xArm Studio 离线安装、备份、回滚与服务版本校验。

外层包解到 ``/tmp``，内层 ``/tmp/linux/xarm.tar.gz`` 解到 ``/tmp/linux``，
再把 ``/tmp/linux/xarm/*`` 移入目标目录；``config`` 按文件覆盖。安装成功
立即重启 Studio 服务并核对目标版本：版本一致后清理 ``software-bak`` 再继续；
启动失败只记 warning 继续；版本不一致停止当前设备并保留备份。安装过程失败
立即回滚。
"""

from __future__ import annotations

import json
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import (
    RemoteCommandError,
    ResourceValidationError,
    UpgradeError,
)
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, InstallStep, UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.infrastructure.ssh.output import OUTPUT_TAIL_LINES, collect_output_tail
from xarm_upgrader.progress import (
    DEFAULT_PROGRESS_REPORTER,
    ProgressLogger,
    ProgressReporter,
)
from xarm_upgrader.upgrades.base import BaseUpgrader
from xarm_upgrader.upgrades.boot_script import BootScriptSpec, deploy_boot_script
from xarm_upgrader.upgrades.studio.layout import (
    KEY_FILES,
    REMOTE_BACKUP_DIR,
    REMOTE_LOG_PATH,
    REMOTE_RELEASE_CONFIG,
    REMOTE_ROOT,
    REMOTE_SCRIPT_PATH,
    REMOTE_SOFTWARE_DIR,
    REMOTE_UPLOAD_DIR,
    REMOTE_X86_DAEMON_SCRIPT,
    REMOTE_X86_DAEMON_TMP,
)
from xarm_upgrader.upgrades.studio.package import (
    read_package_info,
    validate_package_version,
)
from xarm_upgrader.upgrades.studio.script import INSTALL_SCRIPT
from xarm_upgrader.upgrades.studio.service import StudioRestartResult, StudioService

#: Studio 安装脚本专用超时。脚本需在 SD 卡上完成双层 tar 解压、删除旧
#: ``software``、搬迁文件并清理 ``/tmp/linux``；现场实测约 60s，且固件安装后
#: I/O 更慢，超过通用 ``COMMAND_TIMEOUT_S``，必须单独留出足够时间。
STUDIO_INSTALL_TIMEOUT_S = 180.0

#: x86_64 控制器 Studio 守护启动脚本正文（路径来自 ``studio.layout``）。
X86_DAEMON_START_SCRIPT = f"""#!/bin/sh

run_path="{REMOTE_SOFTWARE_DIR}/studio"
file_run="{REMOTE_SOFTWARE_DIR}/studio/xarmdaemon"
file="{REMOTE_SOFTWARE_DIR}/xarmdaemon/xarmdaemon"
if [ -f "$file" ]; then
    sudo -u uf mkdir -p $run_path
    sudo chmod u+x $file
    sudo -u uf cp $file $file_run
fi
if [ -f "$file_run" ]; then
    sudo chmod u+x $file_run
    sudo -u uf $file_run &
fi
"""

#: Studio x86_64 守护启动脚本的部署参数；步骤由共享部署 module 执行。
_X86_DAEMON_DEPLOYMENT = BootScriptSpec(
    content=X86_DAEMON_START_SCRIPT,
    local_filename="xarmdaemon.start",
    remote_tmp_path=REMOTE_X86_DAEMON_TMP,
    remote_path=REMOTE_X86_DAEMON_SCRIPT,
    temp_prefix="xarm-studio-init-",
    failure_label="x86 daemon boot script rewrite failed",
)


class StudioInstaller:
    """在控制器上安装 Studio 离线包；不负责控制器重启。

    ``install()`` 与复检后的 ``after_verification()`` 是安装事务边界；
    Studio 服务进程的停止与重启由独立注入的 ``StudioService`` 负责：安装前
    调用 ``stop()``，安装成功后立即调用 ``restart(expected_version=...)``
    校验目标版本并根据结果清理备份或停止流程。远端布局与关键文件清单由
    ``studio.layout`` 提供。
    """

    def __init__(
        self,
        *,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
        service: StudioService | None = None,
    ) -> None:
        self._reporter = reporter
        self._service = service or StudioService()

    def _log(self, device: DeviceSession) -> ProgressLogger:
        """当前设备的 studio 模块日志；不依赖全局 logger。"""
        return self._reporter.for_device(str(getattr(device, "ip", "-")), "studio")

    def install(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package: Package,
    ) -> InstallReport:
        """执行结构校验、备份、安装、关键文件校验、配置写回与安装后服务校验。

        安装事务成功时立即重启 Studio 服务并读取版本与目标版本比较：
        版本一致则清理 ``software-bak`` 后继续；启动失败只记 warning 继续；
        版本不一致返回失败报告并保留备份（不自动回滚已安装文件）。安装脚本、
        关键文件或配置阶段失败仍立即回滚，回滚本身失败返回
        ``STUDIO_ROLLBACK_FAILED``。
        """
        started = datetime.now(timezone.utc)
        steps: list[InstallStep] = []
        package_path = Path(package.path)
        studio_log = self._log(device)

        inspection = package.inspection
        if inspection is not None and inspection.key_file_sizes:
            if not inspection.declared_version.same_as(package.version):
                return _failed(
                    started,
                    package_path,
                    steps,
                    step="check_package",
                    reason=(
                        "package inner version does not match the planned version: "
                        f"package={inspection.declared_version.normalized}, "
                        f"planned={package.version.normalized}"
                    ),
                    error_code=ErrorCode.STUDIO_INSTALL_FAILED,
                    package_sha256=package.sha256,
                    version_before=context.versions.studio,
                )
            package_version = inspection.declared_version
            key_file_sizes = dict(inspection.key_file_sizes)
        else:
            try:
                package_info = read_package_info(package_path)
            except ResourceValidationError as exc:
                return _failed(
                    started,
                    package_path,
                    steps,
                    step="inspect_package",
                    reason=str(exc),
                    error_code=exc.code,
                    package_sha256=package.sha256,
                    version_before=context.versions.studio,
                )
            try:
                package_version = validate_package_version(
                    package_info, package.version, package_path
                )
            except ResourceValidationError as exc:
                return _failed(
                    started,
                    package_path,
                    steps,
                    step="check_package",
                    reason=str(exc),
                    error_code=ErrorCode.STUDIO_INSTALL_FAILED,
                    package_sha256=package.sha256,
                    version_before=context.versions.studio,
                )
            key_file_sizes = package_info.key_file_sizes
        steps.append(InstallStep(name="inspect_package", message=package_version.normalized))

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

        # 安装脚本会用包内 config/* 覆盖现场；先留存现场 release_config.json，
        # 供写回时兜底。
        try:
            previous_config = self._read_release_config(device, context)
        except RemoteCommandError as exc:
            steps.append(
                InstallStep(
                    name="read_release_config",
                    succeeded=False,
                    message=str(exc),
                    error_code=exc.code,
                )
            )
            return _failed(
                started,
                package_path,
                steps,
                step="read_release_config",
                reason=str(exc),
                error_code=exc.code,
                package_sha256=package.sha256,
                version_before=context.versions.studio,
            )

        # 只有 backup_software 成功后 ``software`` 才被移走；在此之前失败绝不能
        # 回滚，否则会 ``rm -rf`` 删掉仍在使用的现场目录。
        backup_created = False
        config_step: InstallStep | None = None
        output_tail: tuple[str, ...] = ()
        install_attempted = False
        try:
            studio_log.info("stopping Studio processes")
            stop_result = self._service.stop(
                device,
                command_timeout_s=context.command_timeout_s,
            )
            steps.append(InstallStep(name="stop_studio", message=stop_result.message))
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
            steps.append(self._verify_key_files(device, context, key_file_sizes))
            studio_log.info("key files verified; writing release_config.json")
            config_step = self._write_release_config(
                device, context, package_version.normalized, previous_config
            )
            steps.append(config_step)
            if context.device.architecture is Architecture.X86_64:
                studio_log.info("rewriting the x86_64 daemon boot script")
                steps.append(self._rewrite_x86_daemon_script(device, context))
        except UpgradeError as exc:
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

        post_steps, post_warnings, failure_step, failure_code, failure_reason = (
            self._restart_and_verify_after_install(
                device,
                context,
                package_version,
                studio_log,
            )
        )
        steps.extend(post_steps)
        if failure_code is not None:
            return InstallReport(
                item=UpgradeItemType.STUDIO,
                started_at=started,
                finished_at=datetime.now(timezone.utc),
                package_path=package_path,
                package_sha256=package.sha256,
                steps=tuple(steps),
                version_before=context.versions.studio,
                requires_reboot_verification=False,
                failure_step=failure_step,
                error_code=failure_code,
                reason=failure_reason,
                output_tail=output_tail,
            )

        backup_cleaned = any(
            step.name == "cleanup_backup" and step.succeeded for step in post_steps
        )
        warnings = [
            "studio service was restarted and its installed version was verified "
            "immediately after installation",
            *post_warnings,
        ]
        if not backup_cleaned:
            warnings.append(
                f"backup directory {REMOTE_BACKUP_DIR} is kept until the post-reboot "
                "verification passes"
            )
        if config_step is not None and not config_step.succeeded:
            warnings.append(
                f"release_config.json was not updated: {config_step.message or 'unknown reason'}"
            )
        studio_log.info(
            "Studio %s files installed and service version verified",
            package_version.normalized,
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
        """复检通过后删除 ``software-bak``；作为早清理未执行或失败时的幂等兜底。

        安装后版本校验成功时备份已被立即清理；启动失败、版本校验失败或
        早清理失败时备份保留，本方法仍只在重启复检通过后调用。
        """
        return (self._cleanup_backup(device, context),)

    def _restart_and_verify_after_install(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package_version: Version,
        studio_log: ProgressLogger,
    ) -> tuple[list[InstallStep], list[str], str | None, ErrorCode | None, str | None]:
        """安装成功后重启 Studio 服务、核对目标版本并清理 ``software-bak``。

        返回 ``(steps, warnings, failure_step, error_code, failure_reason)``。
        只有“启动成功但读到的版本不是目标版本”会返回失败字段；启动脚本缺失、
        停止未确认、启动命令失败、等待服务恢复超时或读取版本失败都只记录
        warning 并继续后续流程。按约定，安装阶段的上传脚本与包已由
        ``_cleanup_remote_artifacts`` 删除，安装脚本自身清理 ``/tmp/linux``，
        本方法清理成功时只处理 ``software-bak``。
        """
        steps: list[InstallStep] = []
        warnings: list[str] = []
        studio_log.info(
            "restarting Studio service to verify version %s", package_version.normalized
        )
        try:
            result = self._service.restart(
                device,
                command_timeout_s=context.command_timeout_s,
                studio_version_reader=device.read_studio_version,
                expected_version=package_version,
            )
        except UpgradeError as exc:
            reason = f"Studio service restart failed: {exc}"
            message = (
                f"Studio service restart failed; continuing without cleaning the backup "
                f"[{exc.code.value}]: {reason}"
            )
            studio_log.warning("%s", message)
            steps.append(
                InstallStep(
                    name="restart_studio",
                    succeeded=False,
                    message=reason,
                    error_code=exc.code,
                )
            )
            warnings.append(message)
            return steps, warnings, None, None, None

        self._log_restart_result(studio_log, result)
        if result.error_code is ErrorCode.STUDIO_UPDATE_VERIFICATION_FAILED:
            actual = "unknown" if result.version_after is None else result.version_after.normalized
            reason = result.reason or (
                f"Studio version is {actual}, expected {package_version.normalized}"
            )
            studio_log.warning(
                "Studio update version verification failed; keeping %s and stopping "
                "this device: %s",
                REMOTE_BACKUP_DIR,
                reason,
            )
            steps.append(
                InstallStep(
                    name="restart_studio",
                    message=_restart_summary(result),
                )
            )
            steps.append(
                InstallStep(
                    name="verify_studio_version",
                    succeeded=False,
                    message=reason,
                    error_code=result.error_code,
                )
            )
            return (
                steps,
                warnings,
                result.failure_step or "verify_studio_version",
                result.error_code,
                reason,
            )

        if not result.succeeded:
            code = result.error_code or ErrorCode.STUDIO_RESTART_FAILED
            reason = result.reason or "Studio service restart failed"
            message = (
                f"Studio service restart failed; continuing without cleaning the backup "
                f"[{code.value}]: {reason}"
            )
            studio_log.warning("%s", message)
            steps.append(
                InstallStep(
                    name="restart_studio",
                    succeeded=False,
                    message=reason,
                    error_code=code,
                )
            )
            warnings.append(message)
            return steps, warnings, None, None, None

        installed_version = result.version_after or package_version
        studio_log.info(
            "Studio service restarted and verified at version %s "
            "(pid=%s, attempts=%d, waited=%.1fs)",
            installed_version.normalized,
            result.start_pid or "-",
            result.read_attempts,
            result.waited_s,
        )
        steps.append(InstallStep(name="restart_studio", message=_restart_summary(result)))
        steps.append(
            InstallStep(name="verify_studio_version", message=installed_version.normalized)
        )
        studio_log.info("cleaning Studio upgrade residual %s", REMOTE_BACKUP_DIR)
        cleanup_step = self._cleanup_backup(device, context)
        steps.append(cleanup_step)
        if cleanup_step.succeeded:
            studio_log.info("Studio upgrade residual removed: %s", REMOTE_BACKUP_DIR)
        else:
            message = (
                "Studio backup cleanup failed; continuing: "
                f"[{ErrorCode.STUDIO_CLEANUP_FAILED.value}] "
                f"{cleanup_step.message or 'no detail'}"
            )
            studio_log.warning("%s", message)
            warnings.append(message)
        return steps, warnings, None, None, None

    @staticmethod
    def _log_restart_result(studio_log: ProgressLogger, result: StudioRestartResult) -> None:
        """记录 Studio 服务重启各步骤结果，供日志定位启动失败位置。"""
        for step in result.steps:
            if step.succeeded:
                detail = f": {step.message}" if step.message else ""
                studio_log.info("Studio restart step %s completed%s", step.name, detail)
            else:
                studio_log.warning(
                    "Studio restart step %s failed: %s",
                    step.name,
                    step.message or "no detail",
                )

    def _cleanup_backup(
        self,
        device: DeviceSession,
        context: UpgradeContext,
    ) -> InstallStep:
        """删除 ``software-bak``；失败返回带稳定错误码的失败步骤。"""
        try:
            result = device.execute_command(
                f"rm -rf {REMOTE_BACKUP_DIR}",
                timeout_s=context.command_timeout_s,
                sudo=True,
            )
        except RemoteCommandError as exc:
            return InstallStep(
                name="cleanup_backup",
                succeeded=False,
                message=str(exc),
                error_code=ErrorCode.STUDIO_CLEANUP_FAILED,
            )
        if not result.succeeded:
            return InstallStep(
                name="cleanup_backup",
                exit_status=result.exit_status,
                succeeded=False,
                message=_preview(result),
                error_code=ErrorCode.STUDIO_CLEANUP_FAILED,
            )
        return InstallStep(name="cleanup_backup", exit_status=result.exit_status)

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
        """建立本轮 ``software-bak`` 备份；固定执行 chown → rm -rf → mv。

        与旧生产工具 ``remote_cmd.py:421-425`` 一致，不做残留检查或条件
        删除，确保旧备份不会与 ``mv`` 目标冲突，也不阻断安装。
        """
        commands = (
            f"chown -R uf:uf {REMOTE_SOFTWARE_DIR}",
            f"rm -rf {REMOTE_BACKUP_DIR}",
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
        """经 SFTP 上传安装脚本并赋予执行权限。"""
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
        """执行安装脚本；返回原始输出，由调用方判定退出码。

        安装脚本耗时明显高于普通远端命令，使用独立超时，避免在 SD 卡解压
        与搬迁文件期间被通用 60s 超时打断并触发回滚。
        """
        return device.execute_command(
            f"{REMOTE_SCRIPT_PATH} {remote_package} {REMOTE_ROOT}",
            timeout_s=max(context.command_timeout_s, STUDIO_INSTALL_TIMEOUT_S),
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
        key_file_sizes: dict[str, int],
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
            expected = key_file_sizes.get(name)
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

        安装脚本会用包内 ``config/*`` 覆盖现场，而包内该文件可能 JSON 语法
        损坏；不先留存现场版本，安装后就无从获得可用基线。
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

    def _rewrite_x86_daemon_script(
        self,
        device: DeviceSession,
        context: UpgradeContext,
    ) -> InstallStep:
        """在 x86_64 控制器上写入 ``/etc/local.d/xarmdaemon.start``。

        部署步骤由共享的启动脚本部署 module 执行；失败时抛出
        ``RemoteCommandError``，由安装事务触发回滚并记为失败。
        """
        return deploy_boot_script(
            device,
            _X86_DAEMON_DEPLOYMENT,
            command_timeout_s=context.command_timeout_s,
            transfer_timeout_s=context.transfer_timeout_s,
        )

    def _rollback(self, device: DeviceSession, context: UpgradeContext) -> InstallStep:
        """回滚到 ``software-bak``，逐条执行并检查退出码。"""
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


def _restart_summary(result: StudioRestartResult) -> str:
    """重启结果的一行摘要，用于安装报告步骤。"""
    return (
        f"pid={result.start_pid or '-'}, attempts={result.read_attempts}, "
        f"waited={result.waited_s:.1f}s"
    )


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
    package_sha256: str | None = None,
    version_before: Version | None = None,
) -> InstallReport:
    """构造安装前失败报告，保留已解析的包摘要与安装前版本。"""
    return InstallReport(
        item=UpgradeItemType.STUDIO,
        started_at=started,
        finished_at=datetime.now(timezone.utc),
        package_path=package_path,
        package_sha256=package_sha256,
        steps=tuple(steps),
        version_before=version_before,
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

    外观层，把会话转交给 ``StudioInstaller``。安装器负责备份、回滚、关键
    文件校验以及安装后立即重启 Studio 服务验证目标版本；升级器与安装器都不
    重启控制器。安装后版本校验成功会立即清理 ``software-bak``；启动失败或
    早清理失败时备份保留，最终重启复检通过后由编排层通过
    ``cleanup_after_verification()`` 调用安装器的 ``after_verification()``
    作为幂等兜底。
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
        """重启复检通过后删除 ``software-bak`` 的幂等兜底。

        版本校验成功时安装阶段已立即清理备份；启动失败、版本校验失败或早
        清理失败时备份保留，只有最终复检通过后才在此再尝试一次。若清理失败，
        备份会残留，下一次 Studio 安装不再阻断，而是保留提示后继续。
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
