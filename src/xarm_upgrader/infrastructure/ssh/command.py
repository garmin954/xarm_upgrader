"""远程命令执行契约与同步实现。

`SshCommandRunner` 在 `SshTransport` 之上提供单条命令的同步执行：

* 每次执行都必须传入正的 ``timeout_s``，缺失或非正值直接报配置错误；
* ``sudo=True`` 时由传输层把密码写入 stdin，命令字符串、结果对象和异常中
  都不出现密码；
* 需要"非零退出码即失败"时使用 ``run_checked()``，异常消息只携带退出码和
  脱敏后的 stderr，不携带完整命令。

这里不拼接脚本、不插入密码，也不做隐式重试；重试策略属于上层编排。
"""

from __future__ import annotations

from typing import Protocol

from xarm_upgrader.domain.exceptions import ConfigurationError, RemoteCommandError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.infrastructure.logging.redaction import redact_text
from xarm_upgrader.infrastructure.ssh.transport import SshTransport

_STDERR_PREVIEW_CHARS = 400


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


class SshCommandRunner:
    """基于 ``SshTransport`` 的同步命令执行器。"""

    def __init__(self, transport: SshTransport) -> None:
        self._transport = transport

    def run(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        """执行一条命令并返回退出码与输出，不因非零退出码抛异常。"""
        if timeout_s <= 0:
            raise ConfigurationError(
                f"command timeout must be positive, got {timeout_s}",
                stage="command",
            )
        if not command.strip():
            raise RemoteCommandError("command must not be empty", stage="command")
        return self._transport.execute(command, timeout_s=timeout_s, sudo=sudo)

    def run_checked(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        """执行命令，非零退出码时抛 ``RemoteCommandError``。

        异常消息只包含退出码和截断、脱敏后的 stderr，避免把命令原文或凭证
        带进日志与报告。
        """
        result = self.run(command, timeout_s=timeout_s, sudo=sudo)
        if not result.succeeded:
            raise RemoteCommandError(
                f"remote command failed with exit status {result.exit_status}: "
                f"{self._preview(result.stderr)}",
                stage="command",
            )
        return result

    @staticmethod
    def _preview(text: str) -> str:
        """返回脱敏并截断的 stderr 预览。"""
        redacted = redact_text(text).strip()
        if not redacted:
            return "<no stderr>"
        if len(redacted) <= _STDERR_PREVIEW_CHARS:
            return redacted
        return redacted[:_STDERR_PREVIEW_CHARS] + "..."


__all__ = ["CommandRunner", "SshCommandRunner"]
