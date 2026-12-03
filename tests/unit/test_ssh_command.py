"""同步远程命令执行器的单元测试。"""

from __future__ import annotations

import pytest

from xarm_upgrader.domain.exceptions import ConfigurationError, RemoteCommandError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.infrastructure.ssh.command import SshCommandRunner


class RecordingTransport:
    """记录调用参数的假传输，模拟 SshTransport 契约。"""

    def __init__(self, result: RemoteCommandResult) -> None:
        self.result = result
        self.calls: list[tuple[str, float, bool]] = []

    def execute(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        self.calls.append((command, timeout_s, sudo))
        return self.result

    def connect(self, **kwargs: object) -> None:  # pragma: no cover - 契约占位
        del kwargs
        raise NotImplementedError

    def upload(self, *args: object, **kwargs: object) -> None:  # pragma: no cover
        del args, kwargs
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - 契约占位
        raise NotImplementedError


def test_run_returns_result_and_passes_timeout() -> None:
    """run 原样返回结果，并传递超时与 sudo 标志。"""
    transport = RecordingTransport(RemoteCommandResult(exit_status=0, stdout="ok\n"))
    runner = SshCommandRunner(transport)

    result = runner.run("uname -m", timeout_s=2.5, sudo=False)

    assert result.stdout == "ok\n"
    assert transport.calls == [("uname -m", 2.5, False)]


def test_run_does_not_raise_on_nonzero_exit() -> None:
    """run 不因非零退出码抛异常，交由调用方判断。"""
    transport = RecordingTransport(RemoteCommandResult(exit_status=7, stderr="boom"))
    runner = SshCommandRunner(transport)

    result = runner.run("false", timeout_s=1.0)

    assert result.exit_status == 7
    assert result.succeeded is False


def test_run_requires_positive_timeout() -> None:
    """超时非正值必须报配置错误，且不接触传输层。"""
    transport = RecordingTransport(RemoteCommandResult(exit_status=0))
    runner = SshCommandRunner(transport)

    with pytest.raises(ConfigurationError):
        runner.run("true", timeout_s=0)
    with pytest.raises(ConfigurationError):
        runner.run("true", timeout_s=-1)
    assert transport.calls == []


def test_run_rejects_blank_command() -> None:
    """空白命令必须在执行前被拒绝。"""
    transport = RecordingTransport(RemoteCommandResult(exit_status=0))
    runner = SshCommandRunner(transport)

    with pytest.raises(RemoteCommandError):
        runner.run("   ", timeout_s=1.0)
    assert transport.calls == []


def test_run_checked_raises_with_redacted_stderr() -> None:
    """非零退出码抛出异常，且异常文本必须脱敏。"""
    transport = RecordingTransport(
        RemoteCommandResult(
            exit_status=1,
            stderr="fatal: password=supersecret not accepted",
        )
    )
    runner = SshCommandRunner(transport)

    with pytest.raises(RemoteCommandError) as caught:
        runner.run_checked("sudo rm -rf /tmp/x", timeout_s=3.0, sudo=True)

    message = str(caught.value)
    assert "supersecret" not in message
    assert "password=***" in message
    assert "exit status 1" in message
    assert transport.calls == [("sudo rm -rf /tmp/x", 3.0, True)]


def test_run_checked_reports_missing_stderr() -> None:
    """stderr 为空时给出明确占位，而不是空消息。"""
    transport = RecordingTransport(RemoteCommandResult(exit_status=2, stderr=""))
    runner = SshCommandRunner(transport)

    with pytest.raises(RemoteCommandError) as caught:
        runner.run_checked("false", timeout_s=1.0)

    assert "<no stderr>" in str(caught.value)


def test_run_checked_truncates_long_stderr() -> None:
    """过长的 stderr 必须截断，避免污染日志。"""
    transport = RecordingTransport(RemoteCommandResult(exit_status=1, stderr="x" * 5000))
    runner = SshCommandRunner(transport)

    with pytest.raises(RemoteCommandError) as caught:
        runner.run_checked("false", timeout_s=1.0)

    message = str(caught.value)
    assert "..." in message
    assert len(message) < 1000


def test_run_checked_returns_successful_result() -> None:
    """退出码为 0 时正常返回结果。"""
    transport = RecordingTransport(RemoteCommandResult(exit_status=0, stdout="done"))
    runner = SshCommandRunner(transport)

    result = runner.run_checked("true", timeout_s=1.0)

    assert result.stdout == "done"
