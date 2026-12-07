"""基于 Paramiko 的 SSH/SFTP 传输实现。

由旧项目 ``common/transport/ssh.py`` 的 ``SSHTransport`` 改造而来，已剥离框架耦合：

* 不使用 ``GLOBAL`` 单例，也不用 ``report_que``；上传进度通过可选回调传递；
* 不内置控制器密码，也不删除 ``~/.ssh/known_hosts``；
* 连接、命令和传输全部带显式超时；
* sudo 密码经 stdin 写入，不会出现在命令字符串、结果对象或日志中。

具体实现与 ``transport.py`` 分离，基础安装不会导入 paramiko；
只有使用 ``device`` 可选依赖时才加载本模块。
"""

from __future__ import annotations

import shlex
import time
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import Any

from xarm_upgrader.domain.exceptions import (
    ConfigurationError,
    RemoteCommandError,
    TransferError,
)
from xarm_upgrader.domain.exceptions import (
    ConnectionError as DeviceConnectionError,
)
from xarm_upgrader.domain.models.commands import RemoteCommandResult

_POLL_INTERVAL_S = 0.01
_READ_CHUNK_BYTES = 32 * 1024
_MAX_OUTPUT_BYTES = 64 * 1024 * 1024

ProgressCallback = Callable[[int, int], None]


def _import_paramiko() -> ModuleType:
    """延迟导入 paramiko，使基础安装保持零额外依赖。"""
    try:
        import paramiko  # type: ignore[import-untyped]
    except ImportError as exc:  # pragma: no cover - 由 monkeypatch 覆盖
        raise DeviceConnectionError(
            "paramiko is required for SSH operations; install the 'device' extra",
            stage="ssh",
            cause=exc,
        ) from exc
    return paramiko


def _require_timeout(timeout_s: float, operation: str) -> None:
    """校验超时为正值；非正值视为配置错误。"""
    if timeout_s <= 0:
        raise ConfigurationError(
            f"{operation} timeout must be positive, got {timeout_s}",
            stage="ssh",
        )


def _validate_remote_path(remote_path: str) -> str:
    """返回规范化后的绝对 POSIX 路径；不合法时抛 ``TransferError``。"""
    if not remote_path or "\x00" in remote_path:
        raise TransferError("remote path is empty or contains NUL", stage="ssh")
    path = PurePosixPath(remote_path)
    if not path.is_absolute():
        raise TransferError(
            f"remote path must be absolute: {remote_path}",
            stage="ssh",
        )
    if any(part == ".." for part in path.parts):
        raise TransferError(
            f"remote path must not contain '..': {remote_path}",
            stage="ssh",
        )
    return str(path)


class ParamikoSshTransport:
    """到控制器的一条同步 SSH/SFTP 连接。

    主机密钥从系统库或显式指定的 ``known_hosts_path`` 加载。默认拒绝未知主机密钥，
    只有显式设置 ``allow_unknown_host_key`` 才自动接受；本实现从不删除或改写用户的
    known_hosts 文件。
    """

    def __init__(
        self,
        *,
        known_hosts_path: Path | None = None,
        allow_unknown_host_key: bool = False,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._known_hosts_path = known_hosts_path
        self._allow_unknown_host_key = allow_unknown_host_key
        self._clock = clock
        self._sleep = sleep
        self._ssh: Any = None
        self._sftp: Any = None
        self._password: str | None = None
        self._host: str | None = None

    @property
    def connected(self) -> bool:
        """当前是否持有一条 SSH 连接。"""
        return self._ssh is not None

    def connect(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        timeout_s: float,
    ) -> None:
        """建立 SSH 连接；凭据永不写入日志。"""
        _require_timeout(timeout_s, "SSH connect")
        if not host:
            raise ConfigurationError("SSH host must not be empty", stage="ssh")
        if not username:
            raise ConfigurationError("SSH username must not be empty", stage="ssh")

        self.close()
        paramiko = _import_paramiko()
        client = paramiko.SSHClient()
        if self._known_hosts_path is None:
            client.load_system_host_keys()
        else:
            client.load_host_keys(str(self._known_hosts_path))
        policy = (
            paramiko.AutoAddPolicy() if self._allow_unknown_host_key else paramiko.RejectPolicy()
        )
        client.set_missing_host_key_policy(policy)
        try:
            client.connect(
                hostname=host,
                port=port,
                username=username,
                password=password,
                timeout=timeout_s,
                banner_timeout=timeout_s,
                auth_timeout=timeout_s,
                allow_agent=False,
                look_for_keys=False,
            )
        except (paramiko.SSHException, OSError, EOFError) as exc:
            client.close()
            raise DeviceConnectionError(
                f"SSH connection to {host}:{port} failed: {exc}",
                stage="ssh",
                cause=exc,
            ) from exc
        self._ssh = client
        self._password = password
        self._host = host

    def execute(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        """同步执行一条命令并返回脱敏后的输出。

        ``command`` 不会写入结果对象，调用方拼入的凭证因此不会经报告泄露。
        ``sudo`` 为真时，实际执行 ``sudo -S -p '' sh -c <加引号的命令>``，
        密码只写入 stdin。
        """
        _require_timeout(timeout_s, "command")
        if not command.strip():
            raise RemoteCommandError("command must not be empty", stage="ssh")
        paramiko = _import_paramiko()
        transport = self._require_transport()

        effective = command
        password_bytes = b""
        if sudo:
            if self._password is None:
                raise ConfigurationError(
                    "sudo was requested but no SSH password is available",
                    stage="ssh",
                )
            password_bytes = self._password.encode("utf-8") + b"\n"
            effective = f"sudo -S -p '' sh -c {shlex.quote(command)}"

        try:
            channel = transport.open_session(timeout=timeout_s)
            channel.settimeout(timeout_s)
            channel.exec_command(effective)
        except (paramiko.SSHException, OSError) as exc:
            raise RemoteCommandError(
                f"cannot start remote command: {exc}",
                stage="ssh",
                cause=exc,
            ) from exc

        try:
            if sudo:
                channel.sendall(password_bytes)
                channel.shutdown_write()
            stdout, stderr, exit_status = self._drain(channel, timeout_s)
        finally:
            channel.close()
        return RemoteCommandResult(
            exit_status=exit_status,
            stdout=stdout,
            stderr=stderr,
        )

    def upload(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
        progress_callback: ProgressCallback | None = None,
    ) -> None:
        """上传单个文件，并校验远端大小与本地一致。"""
        _require_timeout(timeout_s, "upload")
        self._require_transport()
        local = Path(local_path)
        try:
            local_size = local.stat().st_size
        except OSError as exc:
            raise TransferError(
                f"cannot stat local file {local}: {exc}",
                stage="ssh",
                cause=exc,
            ) from exc
        if not local.is_file():
            raise TransferError(f"local path is not a regular file: {local}", stage="ssh")
        target = _validate_remote_path(remote_path)

        paramiko = _import_paramiko()
        sftp = self._open_sftp(timeout_s)
        try:
            sftp.put(
                str(local),
                target,
                callback=progress_callback,
                confirm=True,
            )
            remote_attributes = sftp.stat(target)
        except (paramiko.SSHException, OSError) as exc:
            raise TransferError(
                f"upload of {local.name} to {target} failed: {exc}",
                stage="ssh",
                cause=exc,
            ) from exc
        if remote_attributes.st_size != local_size:
            raise TransferError(
                f"upload size mismatch for {target}: "
                f"local={local_size}, remote={remote_attributes.st_size}",
                stage="ssh",
            )

    def close(self) -> None:
        """尽力关闭连接；不掩盖此前发生的升级错误。"""
        try:
            if self._sftp is not None:
                self._sftp.close()
            if self._ssh is not None:
                self._ssh.close()
        except (OSError, EOFError):
            pass
        finally:
            self._sftp = None
            self._ssh = None
            self._password = None
            self._host = None

    def _require_transport(self) -> Any:
        """返回处于活动状态的底层 transport；不可用时抛连接错误。"""
        if self._ssh is None:
            raise DeviceConnectionError("SSH transport is not connected", stage="ssh")
        transport = self._ssh.get_transport()
        if transport is None:
            raise DeviceConnectionError("SSH transport has no active channel", stage="ssh")
        if not transport.is_active():
            raise DeviceConnectionError("SSH transport is no longer active", stage="ssh")
        return transport

    def _open_sftp(self, timeout_s: float) -> Any:
        """懒加载 SFTP 会话并设置通道超时。"""
        if self._sftp is None:
            paramiko = _import_paramiko()
            try:
                self._sftp = self._ssh.open_sftp()
            except (paramiko.SSHException, OSError) as exc:
                raise TransferError(
                    f"cannot open SFTP session: {exc}",
                    stage="ssh",
                    cause=exc,
                ) from exc
        self._sftp.get_channel().settimeout(timeout_s)
        return self._sftp

    def _drain(self, channel: Any, timeout_s: float) -> tuple[str, str, int]:
        """读取通道直到 EOF，按墙钟 deadline 控制总时长。

        直接用阻塞 ``recv()``：paramiko 在通道 EOF 时返回空 ``bytes``，
        这是唯一可靠的结束信号。轮询 ``recv_ready()`` 会在跨 SSH 包时出现
        假空窗，导致静默截断（实机 15337 字节曾被截到 13202）。

        ``channel.settimeout()`` 已由调用方设置为本次超时，单次 ``recv``
        阻塞不会超过它；这里再叠加墙钟 deadline 防止整体超时。
        """
        paramiko = _import_paramiko()
        deadline = self._clock() + timeout_s
        stdout = bytearray()
        while True:
            if self._clock() >= deadline:
                raise RemoteCommandError(
                    f"remote command timed out after {timeout_s:g}s",
                    stage="ssh",
                )
            try:
                chunk = channel.recv(_READ_CHUNK_BYTES)
            except (paramiko.SSHException, OSError, EOFError) as exc:
                if isinstance(exc, TimeoutError):
                    # paramiko 的 socket.timeout 往往没有文本；给出明确超时信息，
                    # 避免报告里只剩 "cannot read remote output: "。
                    raise RemoteCommandError(
                        f"remote command timed out after {timeout_s:g}s while reading output",
                        stage="ssh",
                        cause=exc,
                    ) from exc
                raise RemoteCommandError(
                    f"cannot read remote output: {exc}",
                    stage="ssh",
                    cause=exc,
                ) from exc
            if not chunk:
                break
            stdout += chunk
            if len(stdout) > _MAX_OUTPUT_BYTES:
                raise RemoteCommandError(
                    f"remote command output exceeded {_MAX_OUTPUT_BYTES} bytes",
                    stage="ssh",
                )
        # 连接中断时，读取 stderr 或退出码也可能抛 paramiko 异常；统一转成
        # RemoteCommandError，保证上层只处理稳定的错误码，不依赖底层异常类型。
        try:
            stderr = bytearray()
            while channel.recv_stderr_ready():
                stderr += channel.recv_stderr(_READ_CHUNK_BYTES)
            exit_status = int(channel.recv_exit_status())
        except (paramiko.SSHException, OSError, EOFError) as exc:
            raise RemoteCommandError(
                f"cannot read remote command result: {exc}",
                stage="ssh",
                cause=exc,
            ) from exc
        if exit_status < 0:
            # paramiko 在通道关闭、未取得退出码时返回 -1。不能把这种情况
            # 当成普通失败退出码，否则上层只能看到 "exit status -1"，
            # 无法区分命令失败与连接中断。
            raise RemoteCommandError(
                "remote command did not return an exit status; the connection may have been closed",
                stage="ssh",
            )
        return (
            bytes(stdout).decode("utf-8", errors="replace"),
            bytes(stderr).decode("utf-8", errors="replace"),
            exit_status,
        )

    @staticmethod
    def _read_available(ready: Callable[[], bool], read: Callable[[int], bytes]) -> bytes:
        """把通道中当前可读的数据一次性读空。"""
        chunks = bytearray()
        while ready():
            chunks += read(_READ_CHUNK_BYTES)
        return bytes(chunks)


__all__ = ["ParamikoSshTransport", "ProgressCallback"]
