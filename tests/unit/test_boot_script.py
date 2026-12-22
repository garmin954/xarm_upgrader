"""共享 x86_64 开机启动脚本部署 module 的单元测试。

用内存假设备验证上传内容、sudo 命令顺序、超时传递、失败清理与错误消息；
不依赖固件或 Studio 安装器。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from xarm_upgrader.domain.exceptions import RemoteCommandError, TransferError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.upgrades.boot_script import BootScriptSpec, deploy_boot_script

_SPEC = BootScriptSpec(
    content="#!/bin/sh\necho ok\n",
    local_filename="boot.start",
    remote_tmp_path="/home/uf/boot.start.tmp",
    remote_path="/etc/local.d/boot.start",
    temp_prefix="test-boot-",
    failure_label="boot script deploy failed",
)


class FakeDevice:
    """记录上传与命令；可注入上传失败、命令失败或清理异常。"""

    def __init__(self) -> None:
        self.uploads: list[tuple[Path, str, float]] = []
        self.uploaded_bytes: dict[str, bytes] = {}
        self.commands: list[tuple[str, bool, float]] = []
        self.fail_upload = False
        self.fail_command: str | None = None
        self.raise_on_cleanup = False

    def upload_file(self, local_path: Path, remote_path: str, *, timeout_s: float) -> None:
        if self.fail_upload:
            raise TransferError("upload failed", stage="transfer")
        self.uploads.append((Path(local_path), remote_path, timeout_s))
        self.uploaded_bytes[remote_path] = Path(local_path).read_bytes()

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        self.commands.append((command, sudo, timeout_s))
        if command.startswith("rm -f ") and self.raise_on_cleanup:
            raise RemoteCommandError("cleanup unavailable", stage="cleanup")
        if self.fail_command is not None and command.startswith(self.fail_command):
            return RemoteCommandResult(1, stderr="denied")
        return RemoteCommandResult(0)


def test_deploy_uploads_then_moves_chowns_and_chmods_with_sudo() -> None:
    device = FakeDevice()

    step = deploy_boot_script(
        device,  # type: ignore[arg-type]
        _SPEC,
        command_timeout_s=12.0,
        transfer_timeout_s=34.0,
    )

    assert step.name == "rewrite_init_script"
    assert step.succeeded is True
    assert step.message == _SPEC.remote_path
    assert device.uploaded_bytes[_SPEC.remote_tmp_path] == _SPEC.content.encode()
    assert b"\r\n" not in device.uploaded_bytes[_SPEC.remote_tmp_path]
    assert device.uploads[0][2] == 34.0
    assert device.commands == [
        (f"mv {_SPEC.remote_tmp_path} {_SPEC.remote_path}", True, 12.0),
        (f"chown root:root {_SPEC.remote_path}", True, 12.0),
        (f"chmod 0744 {_SPEC.remote_path}", True, 12.0),
    ]


@pytest.mark.parametrize(
    ("verb", "command"),
    [
        ("mv ", f"mv {_SPEC.remote_tmp_path} {_SPEC.remote_path}"),
        ("chown ", f"chown root:root {_SPEC.remote_path}"),
        ("chmod ", f"chmod 0744 {_SPEC.remote_path}"),
    ],
)
def test_deploy_failure_cleans_temp_and_raises_with_stage(
    verb: str,
    command: str,
) -> None:
    device = FakeDevice()
    device.fail_command = verb

    with pytest.raises(RemoteCommandError) as caught:
        deploy_boot_script(
            device,  # type: ignore[arg-type]
            _SPEC,
            command_timeout_s=12.0,
            transfer_timeout_s=34.0,
        )

    assert caught.value.stage == "rewrite_init_script"
    assert caught.value.code.value == "REMOTE_COMMAND_FAILED"
    assert verb.strip() in str(caught.value)
    assert _SPEC.failure_label in str(caught.value)
    assert "denied" in str(caught.value)
    assert device.commands[-1] == (f"rm -f {_SPEC.remote_tmp_path}", False, 12.0)
    assert device.commands[-2][0] == command


def test_deploy_cleanup_failure_does_not_mask_original_error() -> None:
    device = FakeDevice()
    device.fail_command = "mv "
    device.raise_on_cleanup = True

    with pytest.raises(RemoteCommandError) as caught:
        deploy_boot_script(
            device,  # type: ignore[arg-type]
            _SPEC,
            command_timeout_s=12.0,
            transfer_timeout_s=34.0,
        )

    assert caught.value.stage == "rewrite_init_script"
    assert "mv" in str(caught.value)
    assert device.commands[-1][0] == f"rm -f {_SPEC.remote_tmp_path}"


def test_deploy_upload_failure_runs_no_commands() -> None:
    device = FakeDevice()
    device.fail_upload = True

    with pytest.raises(TransferError):
        deploy_boot_script(
            device,  # type: ignore[arg-type]
            _SPEC,
            command_timeout_s=12.0,
            transfer_timeout_s=34.0,
        )

    assert device.commands == []
