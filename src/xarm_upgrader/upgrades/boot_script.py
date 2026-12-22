"""x86_64 控制器开机启动脚本的原子部署。

固件与 Studio 安装器都要把启动脚本部署到 ``/etc/local.d``：经 SFTP 上传到
远端临时路径，再逐条 ``sudo`` 移动、设置 ``root:root`` 与 ``0744`` 权限；
任一步失败都尽力删除临时文件并抛出带稳定 stage 的 ``RemoteCommandError``。
本模块只封装这套部署步骤；所有 I/O 经 ``DeviceSession`` 端口。
"""

from __future__ import annotations

import contextlib
import tempfile
from dataclasses import dataclass
from pathlib import Path

from xarm_upgrader.domain.exceptions import RemoteCommandError, UpgradeError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.upgrade import InstallStep
from xarm_upgrader.domain.ports import DeviceSession


@dataclass(frozen=True, slots=True)
class BootScriptSpec:
    """一次开机启动脚本部署的固定参数。"""

    content: str
    local_filename: str
    remote_tmp_path: str
    remote_path: str
    temp_prefix: str
    failure_label: str


def deploy_boot_script(
    device: DeviceSession,
    spec: BootScriptSpec,
    *,
    command_timeout_s: float,
    transfer_timeout_s: float,
) -> InstallStep:
    """上传并以 root 身份原子部署一个开机启动脚本。

    失败清理只尽力执行，不能掩盖原始失败原因；步骤名统一为
    ``rewrite_init_script``，供安装报告记录。
    """
    with tempfile.TemporaryDirectory(prefix=spec.temp_prefix) as tmp_dir:
        local_script = Path(tmp_dir) / spec.local_filename
        local_script.write_text(spec.content, encoding="utf-8", newline="\n")
        device.upload_file(
            local_script,
            spec.remote_tmp_path,
            timeout_s=transfer_timeout_s,
        )
    commands = (
        f"mv {spec.remote_tmp_path} {spec.remote_path}",
        f"chown root:root {spec.remote_path}",
        f"chmod 0744 {spec.remote_path}",
    )
    try:
        for command in commands:
            result = device.execute_command(
                command,
                timeout_s=command_timeout_s,
                sudo=True,
            )
            if not result.succeeded:
                raise RemoteCommandError(
                    f"{spec.failure_label} at {command.split()[0]}: {_preview(result)}",
                    stage="rewrite_init_script",
                )
    except RemoteCommandError:
        # 失败时尽力清理临时脚本；清理失败不能掩盖原始失败原因。
        with contextlib.suppress(UpgradeError):
            device.execute_command(
                f"rm -f {spec.remote_tmp_path}",
                timeout_s=command_timeout_s,
            )
        raise
    return InstallStep(name="rewrite_init_script", message=spec.remote_path)


def _preview(result: RemoteCommandResult) -> str:
    """截断输出预览，避免错误消息过长。"""
    text = (result.stderr or result.stdout).strip()
    return text[:400] if text else "<no output>"


__all__ = ["BootScriptSpec", "deploy_boot_script"]
