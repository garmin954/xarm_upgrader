"""SSH/SFTP 传输契约。

具体 Paramiko 实现在
``xarm_upgrader.infrastructure.ssh.paramiko_transport``，该模块延迟导入
paramiko，因此基础安装不需要它。

任何实现都必须去掉旧项目的 ``report_que``、`known_hosts` 删除、硬编码密码
和无超时命令。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from xarm_upgrader.domain.models.commands import RemoteCommandResult


class SshTransport(Protocol):
    """一条 SSH 连接，所有操作都带显式超时。"""

    def connect(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        timeout_s: float,
    ) -> None:
        """建立连接；实现不得记录 ``password``。"""
        ...

    def execute(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        """同步执行一条命令，并施加硬超时。"""
        ...

    def upload(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> None:
        """同步上传；不完整的传输视为失败。"""
        ...

    def close(self) -> None:
        """关闭连接，但不掩盖此前发生的升级错误。"""
        ...


__all__ = ["SshTransport"]
