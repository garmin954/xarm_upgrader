"""基于 fake paramiko 模块的 SSH 传输测试，无需真实 SSH。"""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import ClassVar

import pytest

from xarm_upgrader.domain.exceptions import (
    ConfigurationError,
    RemoteCommandError,
    TransferError,
)
from xarm_upgrader.domain.exceptions import (
    ConnectionError as DeviceConnectionError,
)
from xarm_upgrader.infrastructure.ssh.paramiko_transport import ParamikoSshTransport


class FakeChannel:
    """模拟 paramiko 通道，记录写入内容并可返回预设输出。"""

    def __init__(self) -> None:
        self.sent = bytearray()
        self.closed = False
        self.write_shutdown = False
        self._stdout = b""
        self._stderr = b""
        self._exit_status = 0
        self.exit_ready = True
        self.eof_received = True
        self.executed: str | None = None

    def settimeout(self, timeout: float) -> None:
        del timeout

    def exec_command(self, command: str) -> None:
        self.executed = command

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def shutdown_write(self) -> None:
        self.write_shutdown = True

    def recv_ready(self) -> bool:
        return bool(self._stdout)

    def recv(self, size: int) -> bytes:
        """阻塞式读取；无数据时返回空 bytes 表示 EOF。"""
        if not self._stdout:
            return b""
        chunk, self._stdout = self._stdout[:size], self._stdout[size:]
        return chunk

    def recv_stderr_ready(self) -> bool:
        return bool(self._stderr)

    def recv_stderr(self, size: int) -> bytes:
        chunk, self._stderr = self._stderr[:size], self._stderr[size:]
        return chunk

    def exit_status_ready(self) -> bool:
        return self.exit_ready

    def recv_exit_status(self) -> int:
        return self._exit_status

    def close(self) -> None:
        self.closed = True


class FakeTransport:
    """模拟 paramiko transport，返回固定通道。"""

    def __init__(self) -> None:
        self.channel = FakeChannel()

    def is_active(self) -> bool:
        return True

    def open_session(self, timeout: float) -> FakeChannel:
        del timeout
        return self.channel


class FakeSftp:
    """模拟 SFTP 会话，记录 put 调用并返回预设远端大小。"""

    def __init__(self, remote_size: int) -> None:
        self.remote_size = remote_size
        self.put_calls: list[tuple[str, str]] = []

    def get_channel(self) -> types.SimpleNamespace:
        return types.SimpleNamespace(settimeout=lambda _t: None)

    def put(self, local: str, remote: str, *, callback: object, confirm: bool) -> None:
        del callback, confirm
        self.put_calls.append((local, remote))

    def stat(self, remote: str) -> types.SimpleNamespace:
        del remote
        return types.SimpleNamespace(st_size=self.remote_size)

    def close(self) -> None: ...


class FakeSSHClient:
    """模拟 paramiko SSHClient，记录连接参数。"""

    instances: ClassVar[list[FakeSSHClient]] = []

    def __init__(self) -> None:
        self.host_keys: object = None
        self.policy: object = None
        self.connected_with: dict[str, object] = {}
        self.closed = False
        self.transport = FakeTransport()
        self.sftp = FakeSftp(remote_size=0)
        FakeSSHClient.instances.append(self)

    def load_system_host_keys(self) -> None:
        self.host_keys = "system"

    def load_host_keys(self, path: str) -> None:
        self.host_keys = path

    def set_missing_host_key_policy(self, policy: object) -> None:
        self.policy = policy

    def connect(self, **kwargs: object) -> None:
        self.connected_with = kwargs

    def get_transport(self) -> FakeTransport:
        return self.transport

    def open_sftp(self) -> FakeSftp:
        return self.sftp

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def fake_paramiko(monkeypatch: pytest.MonkeyPatch) -> types.SimpleNamespace:
    """注入 fake paramiko 模块，避免真实网络依赖。"""
    FakeSSHClient.instances.clear()
    module = types.SimpleNamespace(
        SSHClient=FakeSSHClient,
        AutoAddPolicy=lambda: "auto-add",
        RejectPolicy=lambda: "reject",
        SSHException=type("SSHException", (Exception,), {}),
    )
    monkeypatch.setitem(sys.modules, "paramiko", module)
    return module


@pytest.fixture
def transport() -> ParamikoSshTransport:
    return ParamikoSshTransport()


def _connect(transport: ParamikoSshTransport, **overrides: object) -> None:
    """用默认参数建立连接，允许按用例覆盖部分字段。"""
    kwargs: dict[str, object] = {
        "host": "192.168.1.76",
        "port": 22,
        "username": "uf",
        "password": "secret-value",
        "timeout_s": 5.0,
    }
    kwargs.update(overrides)
    transport.connect(**kwargs)  # type: ignore[arg-type]


def test_connect_uses_explicit_timeouts_and_rejects_unknown_host(
    fake_paramiko: types.SimpleNamespace,
    transport: ParamikoSshTransport,
) -> None:
    """连接必须显式设置各类超时，并默认拒绝未知主机密钥。"""
    del fake_paramiko
    _connect(transport)

    client = FakeSSHClient.instances[-1]
    assert client.policy == "reject"
    assert client.connected_with["timeout"] == 5.0
    assert client.connected_with["banner_timeout"] == 5.0
    assert client.connected_with["auth_timeout"] == 5.0
    assert client.connected_with["allow_agent"] is False
    assert client.connected_with["look_for_keys"] is False


def test_connect_can_use_dedicated_known_hosts(
    fake_paramiko: types.SimpleNamespace,
    transport: ParamikoSshTransport,
) -> None:
    """可指定专用 known_hosts 文件，而不是删除用户默认文件。"""
    del fake_paramiko
    custom = ParamikoSshTransport(known_hosts_path=Path("/tmp/known_hosts"))
    _connect(custom)

    client = FakeSSHClient.instances[-1]
    assert client.host_keys == str(Path("/tmp/known_hosts"))
    assert client.policy == "reject"


def test_connect_requires_positive_timeout(
    fake_paramiko: types.SimpleNamespace,
    transport: ParamikoSshTransport,
) -> None:
    """非正超时必须在连接前报配置错误。"""
    del fake_paramiko
    with pytest.raises(ConfigurationError):
        _connect(transport, timeout_s=0)


def test_execute_returns_output_and_never_stores_command(
    fake_paramiko: types.SimpleNamespace,
    transport: ParamikoSshTransport,
) -> None:
    """执行结果携带退出码和输出，但不保存命令原文。"""
    del fake_paramiko
    _connect(transport)
    channel = FakeSSHClient.instances[-1].transport.channel
    channel._stdout = b"hello\n"
    channel._stderr = b""
    channel._exit_status = 3

    result = transport.execute("uname -m", timeout_s=2.0)

    assert result.exit_status == 3
    assert result.stdout == "hello\n"
    assert channel.executed == "uname -m"


def test_execute_with_sudo_sends_password_over_stdin(
    fake_paramiko: types.SimpleNamespace,
    transport: ParamikoSshTransport,
) -> None:
    """sudo 密码只能走 stdin，不得出现在命令字符串中。"""
    del fake_paramiko
    _connect(transport)
    channel = FakeSSHClient.instances[-1].transport.channel

    transport.execute("rm -rf /tmp/x", timeout_s=2.0, sudo=True)

    assert channel.executed is not None
    assert "secret-value" not in channel.executed
    assert channel.executed.startswith("sudo -S -p '' sh -c ")
    assert channel.sent == b"secret-value\n"
    assert channel.write_shutdown is True


def test_execute_timeout_raises_and_closes_channel(
    fake_paramiko: types.SimpleNamespace,
) -> None:
    """命令超时必须抛错并关闭通道。"""
    del fake_paramiko
    clock_values = iter([0.0, 0.0, 0.0, 10.0])
    transport = ParamikoSshTransport(clock=lambda: next(clock_values), sleep=lambda _s: None)
    _connect(transport)
    channel = FakeSSHClient.instances[-1].transport.channel
    channel.exit_ready = False

    def never_returns(_size: int) -> bytes:
        """模拟通道一直有数据但永不 EOF。"""
        return b"x"

    channel.recv = never_returns  # type: ignore[method-assign]

    with pytest.raises(RemoteCommandError):
        transport.execute("sleep 100", timeout_s=1.0)
    assert channel.closed is True


def test_execute_reports_clear_timeout_when_recv_times_out(
    fake_paramiko: types.SimpleNamespace,
) -> None:
    """socket.timeout 的文本通常为空；必须给出明确超时信息（H27）。"""
    del fake_paramiko
    _connect(transport := ParamikoSshTransport())
    channel = FakeSSHClient.instances[-1].transport.channel

    def timed_out(_size: int) -> bytes:
        raise TimeoutError()

    channel.recv = timed_out  # type: ignore[method-assign]

    with pytest.raises(RemoteCommandError) as caught:
        transport.execute("sleep 30", timeout_s=1.0)

    assert "timed out after 1s while reading output" in str(caught.value)
    assert caught.value.code.value == "REMOTE_COMMAND_FAILED"


def test_execute_rejects_missing_exit_status(
    fake_paramiko: types.SimpleNamespace,
) -> None:
    """通道关闭后 recv_exit_status=-1 不能当成普通退出码（H27）。"""
    del fake_paramiko
    _connect(transport := ParamikoSshTransport())
    channel = FakeSSHClient.instances[-1].transport.channel
    channel._exit_status = -1

    with pytest.raises(RemoteCommandError) as caught:
        transport.execute("sleep 30", timeout_s=5.0)

    assert "did not return an exit status" in str(caught.value)
    assert caught.value.code.value == "REMOTE_COMMAND_FAILED"


def test_execute_wraps_ssh_exception_while_reading_stdout(
    fake_paramiko: types.SimpleNamespace,
) -> None:
    """命令执行中连接中断必须转成稳定的 RemoteCommandError（H27）。"""
    _connect(transport := ParamikoSshTransport())
    channel = FakeSSHClient.instances[-1].transport.channel

    def connection_lost(_size: int) -> bytes:
        raise fake_paramiko.SSHException("connection lost")

    channel.recv = connection_lost  # type: ignore[method-assign]

    with pytest.raises(RemoteCommandError) as caught:
        transport.execute("sleep 30", timeout_s=5.0)

    assert "cannot read remote output" in str(caught.value)
    assert caught.value.code.value == "REMOTE_COMMAND_FAILED"
    assert channel.closed is True


def test_execute_wraps_ssh_exception_while_reading_exit_status(
    fake_paramiko: types.SimpleNamespace,
) -> None:
    """读取退出码时连接中断同样必须可判定。"""
    _connect(transport := ParamikoSshTransport())
    channel = FakeSSHClient.instances[-1].transport.channel

    def connection_lost() -> int:
        raise fake_paramiko.SSHException("channel closed")

    channel.recv_exit_status = connection_lost  # type: ignore[method-assign]

    with pytest.raises(RemoteCommandError) as caught:
        transport.execute("uname -m", timeout_s=5.0)

    assert "cannot read remote command result" in str(caught.value)
    assert caught.value.code.value == "REMOTE_COMMAND_FAILED"


def test_execute_waits_for_late_data_before_returning(
    fake_paramiko: types.SimpleNamespace,
) -> None:
    """跨多个 SSH 包的数据必须完整读取，不能截断。

    实机回归：release_config.json 15337 字节，轮询 recv_ready 的实现
    只读到 13202 字节。阻塞 recv 直到空 bytes 才是可靠判据。
    """
    del fake_paramiko
    _connect(transport := ParamikoSshTransport())
    channel = FakeSSHClient.instances[-1].transport.channel
    payload = b"x" * 15337
    channel._stdout = payload

    result = transport.execute("cat big.json", timeout_s=60.0)

    assert len(result.stdout) == 15337
    assert result.stdout == payload.decode()


def test_upload_verifies_remote_size(
    fake_paramiko: types.SimpleNamespace,
    transport: ParamikoSshTransport,
    tmp_path: Path,
) -> None:
    """上传后必须比对远端大小。"""
    del fake_paramiko
    _connect(transport)
    local = tmp_path / "pkg.bin"
    local.write_bytes(b"abcd")
    client = FakeSSHClient.instances[-1]
    client.sftp = FakeSftp(remote_size=4)

    transport.upload(local, "/home/uf/pkg.bin", timeout_s=3.0)

    assert client.sftp.put_calls == [(str(local), "/home/uf/pkg.bin")]


def test_upload_size_mismatch_is_failure(
    fake_paramiko: types.SimpleNamespace,
    transport: ParamikoSshTransport,
    tmp_path: Path,
) -> None:
    """远端大小与本地不一致视为传输失败。"""
    del fake_paramiko
    _connect(transport)
    local = tmp_path / "pkg.bin"
    local.write_bytes(b"abcd")
    FakeSSHClient.instances[-1].sftp = FakeSftp(remote_size=3)

    with pytest.raises(TransferError):
        transport.upload(local, "/home/uf/pkg.bin", timeout_s=3.0)


def test_upload_rejects_relative_or_traversal_paths(
    fake_paramiko: types.SimpleNamespace,
    transport: ParamikoSshTransport,
    tmp_path: Path,
) -> None:
    """远端路径必须是绝对路径且不含 ``..``。"""
    del fake_paramiko
    _connect(transport)
    local = tmp_path / "pkg.bin"
    local.write_bytes(b"abcd")

    with pytest.raises(TransferError):
        transport.upload(local, "relative/pkg.bin", timeout_s=3.0)
    with pytest.raises(TransferError):
        transport.upload(local, "/home/uf/../etc/pkg.bin", timeout_s=3.0)


def test_upload_requires_positive_timeout(
    fake_paramiko: types.SimpleNamespace,
    transport: ParamikoSshTransport,
    tmp_path: Path,
) -> None:
    """上传超时必须为正值。"""
    del fake_paramiko
    _connect(transport)
    local = tmp_path / "pkg.bin"
    local.write_bytes(b"x")

    with pytest.raises(ConfigurationError):
        transport.upload(local, "/home/uf/pkg.bin", timeout_s=0)


def test_execute_before_connect_is_connection_error(
    fake_paramiko: types.SimpleNamespace,
    transport: ParamikoSshTransport,
) -> None:
    """未连接时执行命令必须报连接错误。"""
    del fake_paramiko
    with pytest.raises(DeviceConnectionError):
        transport.execute("true", timeout_s=1.0)


def test_close_clears_password_and_connections(
    fake_paramiko: types.SimpleNamespace,
    transport: ParamikoSshTransport,
) -> None:
    """关闭后不得残留密码或连接引用。"""
    del fake_paramiko
    _connect(transport)
    transport.close()

    assert transport.connected is False
    assert transport._password is None
