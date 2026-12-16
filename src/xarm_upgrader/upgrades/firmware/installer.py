"""控制器固件安装。

脚本经 SFTP 上传后执行，不使用 ``echo`` 写脚本；``axis`` / ``device_type``
必须来自设备实时读取，每步检查退出码，失败立即停止，不在这里重启控制器。
远端：包上传为 ``/home/uf/xArm/tmp-xArmController``，安装到 ``/home/uf/xArm``，
运行文件 ``xArmX3-controler``（拼写如此）。
"""

from __future__ import annotations

import contextlib
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import RemoteCommandError, TransferError, UpgradeError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, InstallStep, UpgradeContext
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.infrastructure.ssh.output import OUTPUT_TAIL_LINES, collect_output_tail
from xarm_upgrader.progress import (
    DEFAULT_PROGRESS_REPORTER,
    ProgressLogger,
    ProgressReporter,
)

REMOTE_WORK_DIR = "/home/uf/xArm"
REMOTE_PACKAGE_NAME = "tmp-xArmController"
REMOTE_SCRIPT_PATH = "/home/uf/install_firmware.sh"
REMOTE_LOG_PATH = "/home/uf/install_firmware.log"

#: 安装脚本正文。参数：$1 包路径，$2 目标目录，$3 轴数，$4 机型编号。
INSTALL_SCRIPT = """#!/bin/bash
function install() {
    set +e
    echo "start install" >> /home/uf/install_firmware.log
    rm -rf /tmp/xarmcontroller
    set -e
    tar -xhf $1 -C /tmp
    set +e
    rm -f $1
    set -e
    controller_is_exists=0
    unpack_path=/tmp/xarmcontroller
    for ele in `ls $unpack_path`
    do
        if [ "$ele" = "xarm$3-type$4-controller" ] \
            || [ "$ele" = "xarm$3-controller" ] \
            || [ "$ele" = "xArmController" ]; then
            controller_is_exists=1
        fi
    done
    if [ $controller_is_exists -ne 1 ]; then
        echo "controller is not in pack, exit" >> /home/uf/install_firmware.log
        rm -rf $unpack_path
        exit 1
    fi
    echo "controller_is_exists: $controller_is_exists" >> /home/uf/install_firmware.log
    set +e
    rm -f $2/xarm$3-type$4-controller
    rm -f $2/xarm$3-controller
    rm -f $2/xArmController
    set -e
    for ele in `ls $unpack_path`
    do
        source=$unpack_path"/"$ele
        target=$2"/"$ele
        if [ -e $target ]; then
            echo "$ele is exist, delete" >> /home/uf/install_firmware.log
            rm -rf $target
        fi
        echo "update $ele" >> /home/uf/install_firmware.log
        mv $source $target
    done
    set +e
    rm -rf $unpack_path
    chmod a+x $2/xarm*-controller
    set -e
    controller=$2"/"xarm$3-type$4-controller
    if [ ! -e $controller ]; then
        controller=$2"/"xarm$3-controller
    fi
    if [ ! -e $controller ]; then
        controller=$2"/"xArmController
    fi
    echo "controller: $controller" >> /home/uf/install_firmware.log
    run_file=$2"/xArmX3-controler"
    if [ -e $controller ]; then
        if [ -e $run_file ]; then
            if [ -h $run_file ]; then
                rm -f $run_file
                echo "create xarmcontroller syslink" >> /home/uf/install_firmware.log
                ln -s $controller $run_file
            else
                rm -f $run_file
                echo "copy xarmcontroller run file" >> /home/uf/install_firmware.log
                cp -f $controller $run_file
            fi
        else
            echo "copy xarmcontroller run file" >> /home/uf/install_firmware.log
            cp -f $controller $run_file
        fi
    else
        echo "install failed, $controller is not exist" >> /home/uf/install_firmware.log
        exit 1
    fi
    set +e
}
source_path=$1
target_path=$2
xarm_axis=$3
xarm_type=$4
echo "source_path=$source_path" > /home/uf/install_firmware.log
echo "target_path=$target_path" >> /home/uf/install_firmware.log
echo "xarm_axis=$xarm_axis" >> /home/uf/install_firmware.log
echo "xarm_type=$xarm_type" >> /home/uf/install_firmware.log
install $source_path $target_path $xarm_axis $xarm_type
"""

#: x86_64 控制器开机启动脚本与临时上传路径（参考旧生产工具的 gentoo_init.start）。
REMOTE_X86_INIT_SCRIPT = "/etc/local.d/gentoo_init.start"
REMOTE_X86_INIT_TMP = "/home/uf/gentoo_init.start.tmp"
X86_INIT_PARAMS = "loutesc"
X86_INIT_SCRIPT_TEMPLATE = """#!/bin/bash

creatdir()
{
    dir="$1"
    if [ ! -d "$dir" ]
    then
        sudo mkdir -p $dir
    fi
}

LOGROOT_PATH="/home/uf/.xArm_log/gentoo_init_screen.log"
creatdir "${LOGROOT_PATH}"

SCREEN_NAME="gentoo_init_screen"
screen -wipe
screen -dmS $SCREEN_NAME
screen -S $SCREEN_NAME -p 0 -X stuff $"date \\n"
screen -S $SCREEN_NAME -p 0 -X stuff $"date >> ${LOGROOT_PATH} \\n"

UF_SCREEN_NAME="uf_init_screen"
su uf -c "screen -wipe"
su uf -c "screen -dmS $UF_SCREEN_NAME"
su uf -c "screen -S $UF_SCREEN_NAME -p 0 -X stuff $\\"date \\n\\""

XARM_SCREEN_NAME="xArm_init_screen"
XARM_PATH="/home/uf/xArm"
screen -wipe
screen -dmS $XARM_SCREEN_NAME
screen -S $XARM_SCREEN_NAME -p 0 -X stuff $"date \\n"
screen -S $XARM_SCREEN_NAME -p 0 -X stuff $"cd ${XARM_PATH} \\n"
#screen -S $XARM_SCREEN_NAME -p 0 -X stuff $"insmod ./xr17v354.ko \\n"
screen -S $XARM_SCREEN_NAME -p 0 -X stuff $"sudo ./xArmX3-controler -%s \\n"
"""

#: 已代入启动参数的 x86_64 开机启动脚本正文。
X86_INIT_SCRIPT = X86_INIT_SCRIPT_TEMPLATE % X86_INIT_PARAMS


class FirmwareInstaller:
    """在控制器上安装固件包；不负责重启或复检。"""

    def __init__(
        self,
        *,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._reporter = reporter

    def _log(self, device: DeviceSession) -> ProgressLogger:
        """当前设备的 firmware 模块日志；不依赖全局 logger。"""
        return self._reporter.for_device(str(getattr(device, "ip", "-")), "firmware")

    def install(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package: Package,
    ) -> InstallReport:
        """上传并安装一个固件包。

        ``context.device.axis_count`` 与 ``context.device.device_type`` 必须
        已由设备实时读取并校验；缺失时直接失败，不使用配置默认值。

        ``context.dry_run`` 为真时只做本地包校验，不建立任何远端写入。
        """
        started = datetime.now(timezone.utc)
        steps: list[InstallStep] = []
        package_path = Path(package.path)

        if context.device.device_type is None:
            return _failed(
                started,
                package_path,
                steps,
                step="validate_identity",
                reason="device_type was not read from the device; refusing to guess",
            )
        if context.device.axis_count <= 0:
            return _failed(
                started,
                package_path,
                steps,
                step="validate_identity",
                reason="axis_count is invalid; refusing to install",
            )
        if not package_path.is_file():
            return _failed(
                started,
                package_path,
                steps,
                step="check_package",
                reason=f"package does not exist: {package_path}",
            )
        steps.append(InstallStep(name="check_package", message=str(package_path)))

        if context.dry_run:
            return InstallReport(
                item=UpgradeItemType.FIRMWARE,
                started_at=started,
                finished_at=datetime.now(timezone.utc),
                package_path=package_path,
                package_sha256=package.sha256,
                steps=tuple(steps),
                version_before=context.versions.firmware,
                warnings=("dry run: no upload or install command was executed",),
            )

        output_tail: tuple[str, ...] = ()
        install_attempted = False
        device_log = self._log(device)
        try:
            device_log.info(
                "uploading package %.1f MB",
                package_path.stat().st_size / (1024 * 1024),
            )
            upload_started = time.monotonic()
            steps.append(self._upload_package(device, context, package_path))
            device_log.info(
                "package uploaded in %.1fs; running install script",
                time.monotonic() - upload_started,
            )
            steps.append(self._upload_script(device, context))
            install_attempted = True
            result = self._run_install(device, context)
            steps.append(
                InstallStep(
                    name="run_install",
                    exit_status=result.exit_status,
                    message=REMOTE_LOG_PATH,
                )
            )
            # 安装脚本把过程写入 REMOTE_LOG_PATH；同时保留命令的 stdout/stderr。
            output_tail = collect_output_tail(
                result.stdout,
                result.stderr,
                self._read_remote_log(device, context),
            )
            if not result.succeeded:
                raise RemoteCommandError(
                    f"install script failed with exit status {result.exit_status}: "
                    f"{result.stderr.strip()[:400]}",
                    stage="run_install",
                )
            if context.device.architecture is Architecture.X86_64:
                device_log.info("rewriting the x86_64 controller boot script")
                steps.append(self._rewrite_x86_init_script(device, context))
            device_log.info(
                "firmware files installed; the version is confirmed after the controller reboot"
            )
        except (TransferError, RemoteCommandError) as exc:
            if install_attempted and not output_tail:
                output_tail = collect_output_tail(self._read_remote_log(device, context))
            return _failed(
                started,
                package_path,
                steps,
                step=exc.stage or "install",
                reason=str(exc),
                error_code=exc.code,
                output_tail=output_tail,
            )
        finally:
            self._cleanup_script(device, context)

        return InstallReport(
            item=UpgradeItemType.FIRMWARE,
            started_at=started,
            finished_at=datetime.now(timezone.utc),
            package_path=package_path,
            package_sha256=package.sha256,
            steps=tuple(steps),
            version_before=context.versions.firmware,
            requires_reboot_verification=True,
            warnings=("firmware version is confirmed only after the controller reboots",),
            output_tail=output_tail,
        )

    def _upload_package(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package_path: Path,
    ) -> InstallStep:
        """把包上传为远端固定文件名。"""
        device.upload_file(
            package_path,
            f"{REMOTE_WORK_DIR}/{REMOTE_PACKAGE_NAME}",
            timeout_s=context.transfer_timeout_s,
        )
        return InstallStep(name="upload_package", message=str(package_path))

    def _upload_script(self, device: DeviceSession, context: UpgradeContext) -> InstallStep:
        """经 SFTP 上传安装脚本并赋予执行权限。"""
        with tempfile.TemporaryDirectory(prefix="xarm-fw-") as tmp_dir:
            local_script = Path(tmp_dir) / "install_firmware.sh"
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
                f"chmod on install script failed: {result.stderr.strip()}",
                stage="upload_script",
            )
        return InstallStep(name="upload_script", message=REMOTE_SCRIPT_PATH)

    def _run_install(self, device: DeviceSession, context: UpgradeContext) -> RemoteCommandResult:
        """执行安装脚本；返回原始输出，由调用方判定退出码。

        不在这里抛异常，是为了让调用方在判定失败前仍能读到 stdout/stderr 与
        远端日志，并写入报告的 ``output_tail``。
        """
        command = (
            f"{REMOTE_SCRIPT_PATH} {REMOTE_WORK_DIR}/{REMOTE_PACKAGE_NAME} "
            f"{REMOTE_WORK_DIR} {context.device.axis_count} {context.device.device_type}"
        )
        return device.execute_command(command, timeout_s=context.command_timeout_s)

    def _rewrite_x86_init_script(
        self,
        device: DeviceSession,
        context: UpgradeContext,
    ) -> InstallStep:
        """在 x86_64 控制器上写入开机启动脚本 ``/etc/local.d/gentoo_init.start``。

        脚本经 SFTP 上传到临时路径，再以 root 移动到目标位置并设置属主与
        权限；任一步失败都抛 ``RemoteCommandError``，安装报告记为失败。
        """
        with tempfile.TemporaryDirectory(prefix="xarm-fw-init-") as tmp_dir:
            local_script = Path(tmp_dir) / "gentoo_init.start"
            local_script.write_text(X86_INIT_SCRIPT, encoding="utf-8", newline="\n")
            device.upload_file(
                local_script,
                REMOTE_X86_INIT_TMP,
                timeout_s=context.transfer_timeout_s,
            )
        commands = (
            f"mv {REMOTE_X86_INIT_TMP} {REMOTE_X86_INIT_SCRIPT}",
            f"chown root:root {REMOTE_X86_INIT_SCRIPT}",
            f"chmod 0744 {REMOTE_X86_INIT_SCRIPT}",
        )
        try:
            for command in commands:
                result = device.execute_command(
                    command,
                    timeout_s=context.command_timeout_s,
                    sudo=True,
                )
                if not result.succeeded:
                    preview = (result.stderr or result.stdout).strip()[:400] or "<no output>"
                    raise RemoteCommandError(
                        "x86 boot script rewrite failed at "
                        f"{command.split()[0]}: {preview}",
                        stage="rewrite_init_script",
                    )
        except RemoteCommandError:
            # 失败时尽力清理临时脚本；清理失败不能掩盖原始失败原因。
            with contextlib.suppress(UpgradeError):
                device.execute_command(
                    f"rm -f {REMOTE_X86_INIT_TMP}",
                    timeout_s=context.command_timeout_s,
                )
            raise
        return InstallStep(name="rewrite_init_script", message=REMOTE_X86_INIT_SCRIPT)

    def _read_remote_log(self, device: DeviceSession, context: UpgradeContext) -> str:
        """读取安装脚本写入的远端日志尾部。

        读取失败只记警告，不覆盖安装结果；日志是诊断信息，不是成功判据。
        """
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

    def _cleanup_script(self, device: DeviceSession, context: UpgradeContext) -> None:
        """尽力删除远端脚本；失败不覆盖安装结果。"""
        with contextlib.suppress(RemoteCommandError):
            device.execute_command(
                f"rm -f {REMOTE_SCRIPT_PATH}",
                timeout_s=context.command_timeout_s,
            )


def _failed(
    started: datetime,
    package_path: Path,
    steps: list[InstallStep],
    *,
    step: str,
    reason: str,
    error_code: ErrorCode = ErrorCode.FIRMWARE_INSTALL_FAILED,
    output_tail: tuple[str, ...] = (),
) -> InstallReport:
    """构造失败报告；失败步骤写入 ``failure_step``。"""
    return InstallReport(
        item=UpgradeItemType.FIRMWARE,
        started_at=started,
        finished_at=datetime.now(timezone.utc),
        package_path=package_path,
        steps=tuple(steps),
        requires_reboot_verification=False,
        failure_step=step,
        error_code=error_code,
        reason=reason,
        output_tail=output_tail,
    )


__all__ = [
    "INSTALL_SCRIPT",
    "REMOTE_LOG_PATH",
    "REMOTE_PACKAGE_NAME",
    "REMOTE_SCRIPT_PATH",
    "REMOTE_WORK_DIR",
    "REMOTE_X86_INIT_SCRIPT",
    "REMOTE_X86_INIT_TMP",
    "X86_INIT_PARAMS",
    "X86_INIT_SCRIPT",
    "X86_INIT_SCRIPT_TEMPLATE",
    "FirmwareInstaller",
]
