"""设备适配器返回的远端命令结果。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RemoteCommandResult:
    """单条远端命令的已脱敏输出。

    刻意不保存原始命令行：其中可能含密码或 Token，绝不能进入报告或日志。
    """

    exit_status: int
    stdout: str = ""
    stderr: str = ""

    @property
    def succeeded(self) -> bool:
        return self.exit_status == 0
