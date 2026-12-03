"""远程命令执行契约，供设备适配器使用。"""

from __future__ import annotations

from typing import Protocol

from xarm_upgrader.domain.models.commands import RemoteCommandResult


class CommandRunner(Protocol):
    """安全执行一条已构造好的远程命令。

    凭证必须通过 sudo stdin 或凭据助手提供，绝不能内嵌在命令字符串或日志里。
    """

    def run(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult: ...
