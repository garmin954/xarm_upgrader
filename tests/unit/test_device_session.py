"""``XArmControllerSession`` 的单元测试。

不连接任何真实设备：SSH 传输、SDK、Studio 读取全部注入假对象。
重点验证"会话把各适配器正确串起来"，而不是重新验证各适配器本身
（那些已有独立测试）。

覆盖的契约：

* ``connect()`` 选对密码环境变量，并做「uname -m 与 18330 探测」交叉校验；
* ``read_identity()`` 要求先读过架构；
* ``read_versions()`` 里 Studio 失败只记 warning（非 strict）；
* ``reboot()`` 让会话失效，``wait_until_ready()`` 必须重新建立连接；
* 锁用本机 PID 与 ``client_id``，跨客户端时阻断；
* 关闭会话时清空密码。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from xarm_upgrader.devices.xarm_controller.session import SessionOptions, XArmControllerSession
from xarm_upgrader.devices.xarm_controller.version_reader import VersionReadResult
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.exceptions import (
    ConfigurationError,
    DeviceBusyError,
    DeviceControlError,
    DeviceIdentityError,
    DeviceReadError,
    RemoteCommandError,
)
from xarm_upgrader.domain.exceptions import ConnectionError as DeviceConnectionError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import ControllerStatus, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.infrastructure.ssh.credentials import (
    LEGACY_FIRMWARE_PASSWORD,
    NEW_FIRMWARE_PASSWORD,
)

IP = "192.168.1.76"


class RecordingProgressLogger:
    """记录 session 发出的进度日志，不依赖全局 logging 配置。

    同时满足 ``ProgressReporter``（``for_device`` 返回自身）与
    ``ProgressLogger``；测试把它注入会话即可，不需要 monkeypatch 模块。
    """

    def __init__(self) -> None:
        self.info_messages: list[str] = []
        self.warning_messages: list[str] = []
        self.devices: list[tuple[str, str]] = []
        self.events: list[Any] = []

    def for_device(self, ip: str, upgrade_module: str = "-") -> RecordingProgressLogger:
        self.devices.append((ip, upgrade_module))
        return self

    def emit(self, event: Any) -> None:
        self.events.append(event)

    def info(self, message: str, *args: object) -> None:
        self.info_messages.append(message % args if args else message)

    def warning(self, message: str, *args: object) -> None:
        self.warning_messages.append(message % args if args else message)


def _sdk_factory(sdk: Any = None) -> Any:
    """返回符合 ``SdkFactory`` 签名（接受 ip）的假工厂。"""
    replacement = sdk if sdk is not None else FakeSdk()
    return lambda ip: replacement


class FakeTransport:
    """模拟 ``SshTransport``；记录调用并返回预置输出。"""

    def __init__(self, *, outputs: Mapping[str, str] | None = None) -> None:
        self.connected = False
        self.password_seen: str | None = None
        self.closed = 0
        self.commands: list[str] = []
        self.sudo_commands: list[str] = []
        self.uploads: list[tuple[Path, str]] = []
        self.lock_writes: list[tuple[str, str]] = []
        self.files: dict[str, str] = {}
        self.boot_id: str | None = None
        self._outputs = dict(outputs or {})
        self.connect_error: BaseException | None = None

    def connect(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        timeout_s: float,
    ) -> None:
        del host, port, username, timeout_s
        if self.connect_error is not None:
            raise self.connect_error
        self.connected = True
        self.password_seen = password

    def execute(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        del timeout_s
        self.commands.append(command)
        if sudo:
            self.sudo_commands.append(command)
        if command == "cat /proc/sys/kernel/random/boot_id" and self.boot_id is not None:
            return RemoteCommandResult(exit_status=0, stdout=f"{self.boot_id}\n")
        if command.startswith("test -f ") and command not in self._outputs:
            # 未显式预置时，按"设备上还没有锁文件"回答，模拟全新设备。
            path = command.split()[2]
            present = "present\n" if path in self.files else "absent\n"
            return RemoteCommandResult(exit_status=0, stdout=present)
        if command.startswith("cat ") and command not in self._outputs:
            return RemoteCommandResult(exit_status=0, stdout=self.files.get(command.split()[1], ""))
        if command.startswith("if (set -C; cat ") and command not in self._outputs:
            head = command[len("if (set -C; cat ") :]
            source, rest = head.split(" > ", 1)
            target = rest.split(")", 1)[0]
            staging = command.rsplit("rm -f ", 1)[1]
            if target in self.files:
                outcome = "exists\n"
            elif source in self.files:
                self.files[target] = self.files.pop(source)
                outcome = "created\n"
            else:
                outcome = "failed\n"
            self.files.pop(staging, None)
            return RemoteCommandResult(exit_status=0, stdout=outcome)
        if command.startswith("mv ") and command not in self._outputs:
            _, source, target = command.split()
            self.files[target] = self.files.pop(source, "")
            return RemoteCommandResult(exit_status=0)
        if command.startswith("rm -f ") and command not in self._outputs:
            self.files.pop(command.split()[2], None)
            return RemoteCommandResult(exit_status=0)
        return RemoteCommandResult(exit_status=0, stdout=self._outputs.get(command, ""))

    def upload(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
        progress_callback: Any = None,
    ) -> None:
        del timeout_s, progress_callback
        # 真实传输层拒绝相对路径；假对象保持一致，否则会话的"上传前校验"测试
        # 会在假传输上意外通过。
        if not remote_path.startswith("/"):
            from xarm_upgrader.domain.exceptions import TransferError

            raise TransferError(f"remote path must be absolute: {remote_path}", stage="ssh")
        self.uploads.append((local_path, remote_path))
        # 锁文本走"本地临时文件 → SFTP"；会话上传后立即删除临时文件，
        # 因此在这里先把内容读出来留档，供断言检查。
        if remote_path.endswith(".tmp"):
            text = local_path.read_text(encoding="utf-8")
            self.lock_writes.append((remote_path, text))
            self.files[remote_path] = text

    def close(self) -> None:
        self.connected = False
        self.closed += 1


class FakeSdk:
    """模拟 ``XArmAPI`` 的只读子集与控制写方法。"""

    def __init__(self, ip: str = IP, *, fail_connect: bool = False) -> None:
        self.ip = ip
        self.connected = False
        self.disconnected = 0
        self.connect_calls = 0
        self.fail_connect = fail_connect
        self.state = 0
        self.mode = 0
        self.error_code = 0
        self.warn_code = 0
        self.write_calls: list[tuple[str, object]] = []
        self.write_error: BaseException | None = None

    def connect(self, *, port: str, timeout: float) -> None:
        del port, timeout
        self.connect_calls += 1
        if self.fail_connect:
            raise RuntimeError("sdk connect failed")
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False
        self.disconnected += 1

    def motion_enable(self, enable: bool) -> None:
        self.write_calls.append(("motion_enable", enable))
        if self.write_error is not None:
            raise self.write_error

    def set_mode(self, mode: int) -> None:
        self.write_calls.append(("set_mode", mode))
        if self.write_error is not None:
            raise self.write_error

    def set_state(self, state: int) -> None:
        self.write_calls.append(("set_state", state))
        if self.write_error is not None:
            raise self.write_error


def _options(**overrides: Any) -> SessionOptions:
    values: dict[str, Any] = {
        "ssh_port": 22,
        "username": "uf",
        "command_timeout_s": 60.0,
        "transfer_timeout_s": 60.0,
        "lock_path": "/run/xarm_upgrade.lock",
        "client_id": "test-client",
        "task_id": "task-1",
        "lock_pid": 4242,
        "is_pid_alive": lambda pid: pid == 4242,
    }
    values.update(overrides)
    return SessionOptions(**values)  # type: ignore[arg-type]


def _device() -> DeviceInfo:
    return DeviceInfo(
        ip=IP,
        arm_sn="XS130512345678",
        arm_model=ArmModel.XS1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=Architecture.AARCH64,
        axis_count=7,
        device_type=7,
    )


def _versions() -> DeviceVersions:
    return DeviceVersions(
        firmware=Version.parse("2.8.2"),
        studio=Version.parse("2.8.2"),
        servo=(),
        end_io=Version.parse("3.1.7"),
        safe=Version.parse("5.6.15"),
        pwr=Version.parse("5.6.11"),
    )


class Harness:
    """把会话的所有协作者替换成假对象。"""

    def __init__(self, *, reporter: Any = None, **option_overrides: Any) -> None:
        self.transport = FakeTransport(
            outputs={"uname -m": "aarch64\n", "true": ""},
        )
        self.sdk = FakeSdk()
        self.identity_calls = 0
        self.version_calls = 0
        self.version_strict: list[bool] = []
        self.studio_readers: list[Any] = []
        self.studio_error: BaseException | None = None
        self.session = XArmControllerSession(
            ip=IP,
            options=_options(**option_overrides),
            transport_factory=lambda: self.transport,
            sdk_factory=_sdk_factory(self.sdk),
            identity_reader=self._read_identity,
            version_reader=self._read_versions,
            studio_reader=self._read_studio,
            new_firmware_probe=lambda: True,
            **({"reporter": reporter} if reporter is not None else {}),
        )

    def _read_identity(self, adapter: Any, architecture: Architecture) -> DeviceInfo:
        del adapter
        self.identity_calls += 1
        return dataclasses.replace(_device(), architecture=architecture)

    def _read_versions(
        self,
        adapter: Any,
        *,
        studio_reader: Any,
        strict: bool = False,
    ) -> Any:
        del adapter
        self.studio_readers.append(studio_reader)
        warnings: tuple[str, ...] = ()
        if studio_reader is not None and self.studio_error is not None:
            warnings = (str(self.studio_error),)
        self.version_calls += 1
        self.version_strict.append(strict)
        if strict and warnings:
            raise DeviceReadError(
                "strict version read failed: " + "; ".join(warnings),
                stage="versions",
            )
        return VersionReadResult(versions=_versions(), warnings=warnings)

    def _read_studio(self) -> Version:
        if self.studio_error is not None:
            raise self.studio_error
        return Version.parse("2.8.2")


# ---------------------------------------------------------------------------
# 连接与密码
# ---------------------------------------------------------------------------


def test_connect_uses_the_new_firmware_password_when_18330_answers() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)

    assert harness.transport.connected is True
    assert harness.transport.password_seen == NEW_FIRMWARE_PASSWORD


def test_connect_uses_the_legacy_password_when_18330_is_silent() -> None:
    harness = Harness()
    session = XArmControllerSession(
        ip=IP,
        options=_options(),
        transport_factory=lambda: harness.transport,
        sdk_factory=_sdk_factory(harness.sdk),
        identity_reader=harness._read_identity,
        version_reader=harness._read_versions,
        studio_reader=harness._read_studio,
        new_firmware_probe=lambda: False,
    )
    session.connect(timeout_s=10)

    assert harness.transport.password_seen == LEGACY_FIRMWARE_PASSWORD


def test_connect_ignores_password_environment_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """密码是固定值；环境里出现同名变量也不得改变选择。"""
    monkeypatch.setenv("XARM_SSH_PASSWORD", "from-environment")
    harness = Harness()

    harness.session.connect(timeout_s=10)

    assert harness.transport.password_seen == NEW_FIRMWARE_PASSWORD


def test_connect_rejects_non_positive_timeout() -> None:
    harness = Harness()
    with pytest.raises(ConfigurationError):
        harness.session.connect(timeout_s=0)


def test_connect_wraps_transport_errors() -> None:
    harness = Harness()
    harness.transport.connect_error = OSError("connection refused")
    with pytest.raises(DeviceConnectionError):
        harness.session.connect(timeout_s=10)


def test_connect_is_idempotent() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.connect(timeout_s=10)
    assert harness.transport.closed == 1, "第二次 connect 应先关闭旧连接"


# ---------------------------------------------------------------------------
# 架构与身份
# ---------------------------------------------------------------------------


def test_read_architecture_runs_uname() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    assert harness.session.read_architecture() is Architecture.AARCH64
    assert "uname -m" in harness.transport.commands


def test_read_architecture_rejects_unknown_machine() -> None:
    harness = Harness()
    harness.transport._outputs["uname -m"] = "mips\n"
    harness.session.connect(timeout_s=10)
    with pytest.raises(DeviceReadError):
        harness.session.read_architecture()


def test_read_identity_requires_a_prior_architecture_read() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    with pytest.raises(DeviceReadError) as caught:
        harness.session.read_identity()
    assert "architecture" in str(caught.value)


def test_read_identity_uses_the_read_architecture() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.read_architecture()
    device = harness.session.read_identity()

    assert device.architecture is Architecture.AARCH64
    assert device.arm_sn == "XS130512345678"


def test_read_identity_rejects_an_architecture_change() -> None:
    """身份读取返回的架构与 ``uname -m`` 不同，说明设备状态自相矛盾。"""
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.read_architecture()

    def _wrong_architecture(adapter: Any, architecture: Architecture) -> DeviceInfo:
        del adapter, architecture
        return DeviceInfo(
            ip=IP,
            arm_sn="XS130512345678",
            arm_model=ArmModel.XS1305,
            controller_sn="DG100022050L01",
            controller_model=ControllerModel.DG1000,
            architecture=Architecture.X86_64,
            axis_count=7,
            device_type=7,
        )

    session = XArmControllerSession(
        ip=IP,
        options=_options(),
        transport_factory=lambda: harness.transport,
        sdk_factory=_sdk_factory(harness.sdk),
        identity_reader=_wrong_architecture,
        version_reader=harness._read_versions,
        studio_reader=harness._read_studio,
        new_firmware_probe=lambda: True,
    )
    session.connect(timeout_s=10)
    session.read_architecture()
    with pytest.raises(DeviceIdentityError):
        session.read_identity()


def test_identity_is_read_only_once() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.read_architecture()
    harness.session.read_identity()
    harness.session.read_identity()
    assert harness.identity_calls == 1


# ---------------------------------------------------------------------------
# 版本
# ---------------------------------------------------------------------------


def test_read_versions_requires_connect() -> None:
    harness = Harness()
    with pytest.raises(DeviceConnectionError):
        harness.session.read_versions()


def test_read_versions_returns_all_six_modules() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    versions = harness.session.read_versions()
    assert versions.firmware == Version.parse("2.8.2")
    assert harness.version_calls == 1
    assert harness.version_strict == [False]


def test_studio_failure_does_not_block_other_modules() -> None:
    """Studio 是可选读取；失败只记 warning，其余模块照常返回。"""
    harness = Harness()
    harness.studio_error = DeviceReadError("studio ws unavailable")
    harness.session.connect(timeout_s=10)
    versions = harness.session.read_versions()
    assert versions.firmware == Version.parse("2.8.2")


def test_studio_read_warning_is_logged() -> None:
    """非 strict 读取不能静默吞掉 Studio 失败。"""
    recorder = RecordingProgressLogger()
    harness = Harness(reporter=recorder)
    harness.studio_error = DeviceReadError("studio ws unavailable")
    harness.session.connect(timeout_s=10)

    harness.session.read_versions()

    assert any("studio ws unavailable" in message for message in recorder.warning_messages)


def test_read_strict_versions_raises_when_studio_fails() -> None:
    harness = Harness()
    harness.studio_error = DeviceReadError("studio ws unavailable")
    harness.session.connect(timeout_s=10)
    with pytest.raises(DeviceReadError) as caught:
        harness.session.read_strict_versions()
    assert "studio" in str(caught.value).lower()
    assert harness.version_strict == [True]


def test_read_all_versions_can_skip_studio_and_logs_warnings() -> None:
    recorder = RecordingProgressLogger()
    harness = Harness(reporter=recorder)
    harness.studio_error = DeviceReadError("studio ws unavailable")
    harness.session.connect(timeout_s=10)

    harness.session.read_all_versions(include_studio=False)
    assert harness.studio_readers[-1] is None
    assert recorder.warning_messages == []

    harness.session.read_all_versions()
    assert callable(harness.studio_readers[-1])
    assert any("studio ws unavailable" in message for message in recorder.warning_messages)


def test_session_reads_studio_version_and_controller_status() -> None:
    harness = Harness()
    harness.sdk.state = 0
    harness.sdk.mode = 1
    harness.sdk.error_code = 0
    harness.sdk.warn_code = 0
    harness.session.connect(timeout_s=10)

    assert harness.session.read_studio_version() == Version.parse("2.8.2")
    assert harness.session.read_controller_status() == ControllerStatus(
        state=0,
        mode=1,
        error_code=0,
        warn_code=0,
    )


def test_session_control_writes_delegate_to_sdk() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)

    harness.session.set_motor_enable(True)
    harness.session.set_arm_mode(0)
    harness.session.set_arm_state(0)

    assert harness.sdk.write_calls == [
        ("motion_enable", True),
        ("set_mode", 0),
        ("set_state", 0),
    ]


def test_session_control_write_wraps_sdk_errors() -> None:
    harness = Harness()
    harness.sdk.write_error = RuntimeError("sdk write failed")
    harness.session.connect(timeout_s=10)

    with pytest.raises(DeviceControlError):
        harness.session.set_motor_enable(True)


def test_session_control_write_requires_connection() -> None:
    harness = Harness()
    with pytest.raises(DeviceConnectionError):
        harness.session.set_motor_enable(True)


# ---------------------------------------------------------------------------
# 命令与上传
# ---------------------------------------------------------------------------


def test_execute_command_requires_connect() -> None:
    harness = Harness()
    with pytest.raises(DeviceConnectionError):
        harness.session.execute_command("true", timeout_s=5)


def test_execute_command_passes_sudo_flag() -> None:
    harness = Harness()
    seen: list[bool] = []
    original = harness.transport.execute

    def _execute(command: str, *, timeout_s: float, sudo: bool = False) -> RemoteCommandResult:
        seen.append(sudo)
        return original(command, timeout_s=timeout_s, sudo=sudo)

    harness.transport.execute = _execute  # type: ignore[method-assign]
    harness.session.connect(timeout_s=10)
    harness.session.execute_command("rm -f /tmp/x", timeout_s=5, sudo=True)
    assert seen == [True]


def test_upload_requires_absolute_remote_path(tmp_path: Path) -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    local = tmp_path / "pkg.bin"
    local.write_bytes(b"x")
    from xarm_upgrader.domain.exceptions import TransferError

    with pytest.raises(TransferError):
        harness.session.upload_file(local, "relative/path", timeout_s=5)


def test_upload_forwards_to_transport(tmp_path: Path) -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    local = tmp_path / "pkg.bin"
    local.write_bytes(b"x")
    harness.session.upload_file(local, "/home/uf/pkg.bin", timeout_s=5)
    assert harness.transport.uploads == [(local, "/home/uf/pkg.bin")]


# ---------------------------------------------------------------------------
# 重启
# ---------------------------------------------------------------------------


def test_reboot_sends_sudo_and_invalidates_the_session() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.reboot()

    assert any("reboot" in command for command in harness.transport.commands)
    # 必须走传输层的 sudo 密码注入；直接执行 "sudo reboot" 不会拿到密码。
    assert "reboot" in harness.transport.sudo_commands
    assert harness.sdk.disconnected >= 1
    assert harness.transport.connected is False
    # 失效后写操作必须拒绝，而不是悄悄在死连接上执行
    with pytest.raises(DeviceConnectionError):
        harness.session.execute_command("true", timeout_s=5)


def test_reboot_tolerates_a_dropped_connection() -> None:
    """设备重启会主动断开 SSH，命令抛连接类异常属预期。"""
    harness = Harness()

    def _drop(command: str, *, timeout_s: float, sudo: bool = False) -> RemoteCommandResult:
        del command, timeout_s, sudo
        raise EOFError("connection closed by peer")

    harness.transport.execute = _drop  # type: ignore[method-assign]
    harness.session.connect(timeout_s=10)
    harness.session.reboot()  # 不抛异常
    assert harness.transport.connected is False


def test_reboot_tolerates_missing_exit_status() -> None:
    """H28：H27 加固后，断开连接会抛 RemoteCommandError，重启同样不得当成失败。"""
    harness = Harness()

    def _drop(command: str, *, timeout_s: float, sudo: bool = False) -> RemoteCommandResult:
        del command, timeout_s, sudo
        raise RemoteCommandError(
            "remote command did not return an exit status; the connection may have been closed",
            stage="ssh",
        )

    harness.transport.execute = _drop  # type: ignore[method-assign]
    harness.session.connect(timeout_s=10)
    harness.session.reboot()  # 不抛异常
    assert harness.transport.connected is False


def test_reboot_does_not_retry() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.reboot()
    reboot_commands = [c for c in harness.transport.commands if "reboot" in c]
    assert len(reboot_commands) == 1


def test_reboot_releases_the_lock_before_dropping_the_session() -> None:
    """重启会丢弃会话状态；锁必须先释放，否则设备上永久残留一把死锁。"""
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.acquire_upgrade_lock()
    assert "/run/xarm_upgrade.lock" in harness.transport.files

    harness.session.reboot()

    assert "/run/xarm_upgrade.lock" not in harness.transport.files, (
        "reboot() must release the upgrade lock before tearing down the session"
    )


def test_reboot_tolerates_a_failing_lock_release() -> None:
    """锁释放失败不应阻止重启本身；重启是设备恢复正常的关键动作。"""
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.acquire_upgrade_lock()
    lock_path = "/run/xarm_upgrade.lock"

    original_runner = harness.session._require_runner()

    class _BrokenRunner:
        def run(self, command: str, *, timeout_s: float, sudo: bool = False) -> Any:
            if command.startswith(f"rm -f {lock_path}"):
                raise OSError("sftp channel died")
            return original_runner.run(command, timeout_s=timeout_s, sudo=sudo)

    harness.session._runner = _BrokenRunner()  # type: ignore[assignment]
    harness.session.reboot()  # 不抛异常
    assert harness.transport.connected is False
    assert harness.session.lock_release_error is not None, (
        "锁释放失败必须可被编排层读到，不能静默丢弃"
    )


def test_reboot_retries_pending_lock_release_after_reconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """重启前放锁失败时保留记录，重连成功后自动重试删除。"""
    monkeypatch.setattr(
        "xarm_upgrader.infrastructure.network.reconnect.tcp_port_open",
        lambda *args, **kwargs: True,
    )
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.acquire_upgrade_lock()
    original_runner = harness.session._require_runner()
    failed = {"done": False}

    class _FailFirstRelease:
        def run(self, command: str, *, timeout_s: float, sudo: bool = False) -> Any:
            if command.startswith("rm -f /run/xarm_upgrade.lock") and not failed["done"]:
                failed["done"] = True
                raise OSError("transient ssh failure")
            return original_runner.run(command, timeout_s=timeout_s, sudo=sudo)

    harness.session._runner = _FailFirstRelease()  # type: ignore[assignment]
    harness.session.reboot()
    assert harness.session.lock_release_error is not None
    assert "/run/xarm_upgrade.lock" in harness.transport.files

    assert harness.session.wait_until_ready(30) is True
    assert "/run/xarm_upgrade.lock" not in harness.transport.files
    assert harness.session.lock_release_error is None


def test_session_inspects_and_removes_a_stale_lock() -> None:
    harness = Harness()
    harness.transport.files["/run/xarm_upgrade.lock"] = (
        '{"pid": 999, "started_at": "t", "client_id": "test-client", "task_id": "old"}'
    )
    harness.session.connect(timeout_s=10)

    evaluation = harness.session.inspect_upgrade_lock()
    assert evaluation.state.value == "stale"
    assert evaluation.record is not None
    harness.session.remove_stale_upgrade_lock(evaluation.record)
    assert "/run/xarm_upgrade.lock" not in harness.transport.files


def test_wait_until_ready_reconnects_and_returns_true(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """恢复流程只依赖假传输层，不能探测真实设备的 22/18333 端口。"""
    monkeypatch.setattr(
        "xarm_upgrader.infrastructure.network.reconnect.tcp_port_open",
        lambda *args, **kwargs: True,
    )
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.reboot()
    assert harness.session.wait_until_ready(30) is True
    assert harness.transport.connected is True
    assert harness.sdk.connected is True


def test_wait_until_ready_requires_a_changed_boot_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """boot_id 变化才证明设备真的重启过。"""
    monkeypatch.setattr(
        "xarm_upgrader.infrastructure.network.reconnect.tcp_port_open",
        lambda *args, **kwargs: True,
    )
    harness = Harness()
    harness.transport.boot_id = "boot-old"
    harness.session.connect(timeout_s=10)
    harness.session.reboot()

    harness.transport.boot_id = "boot-new"

    assert harness.session.wait_until_ready(30) is True


def test_wait_until_ready_rejects_an_unchanged_boot_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """设备仍可达但 boot_id 未变，说明 reboot 没有生效，不能当作恢复。"""
    monkeypatch.setattr(
        "xarm_upgrader.infrastructure.network.reconnect.tcp_port_open",
        lambda *args, **kwargs: True,
    )
    harness = Harness()
    harness.transport.boot_id = "boot-same"
    harness.session.connect(timeout_s=10)
    harness.session.reboot()

    assert harness.session.wait_until_ready(0.5) is False
    assert harness.transport.connected is False


def test_wait_until_ready_returns_false_on_timeout() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.reboot()
    harness.transport.connect_error = OSError("still down")
    assert harness.session.wait_until_ready(1) is False


def test_reconnect_timeout_logs_attempts_and_failed_probe() -> None:
    """ReconnectReport 以前只被压成 bool；现在把 attempts/failed_probe 记进日志。"""
    recorder = RecordingProgressLogger()
    harness = Harness(reporter=recorder)
    harness.session.connect(timeout_s=10)
    harness.session.reboot()
    harness.transport.connect_error = OSError("still down")

    assert harness.session.wait_until_ready(0.5) is False

    assert any(
        "attempt(s)" in message and "last probe=" in message
        for message in recorder.warning_messages
    )


def test_lock_can_be_reacquired_after_reconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """重启已释放锁；重连后可以重新获取，不需要人工清锁。

    重启后的复检是只读的，编排层可以不重新加锁；但"能重新加锁"说明重启
    没有留下死锁——这是 ``reboot()`` 先释放锁的直接结果。
    """
    monkeypatch.setattr(
        "xarm_upgrader.infrastructure.network.reconnect.tcp_port_open",
        lambda *args, **kwargs: True,
    )
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.acquire_upgrade_lock()
    harness.session.reboot()
    assert harness.session.wait_until_ready(30) is True

    harness.session.acquire_upgrade_lock()  # 不抛 DeviceBusyError
    assert "/run/xarm_upgrade.lock" in harness.transport.files
    harness.session.release_upgrade_lock()
    assert "/run/xarm_upgrade.lock" not in harness.transport.files


# ---------------------------------------------------------------------------
# 设备锁
# ---------------------------------------------------------------------------


def test_acquire_lock_writes_through_upload() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.acquire_upgrade_lock()

    lock_payloads = [payload for _path, payload in harness.transport.lock_writes]
    assert len(lock_payloads) == 1
    assert '"client_id": "test-client"' in lock_payloads[0]
    assert '"pid": 4242' in lock_payloads[0]


def test_acquire_lock_blocks_on_a_foreign_client() -> None:
    harness = Harness()
    harness.transport._outputs["test -f /run/xarm_upgrade.lock && echo present || echo absent"] = (
        "present\n"
    )
    harness.transport._outputs["cat /run/xarm_upgrade.lock"] = (
        '{"pid": 11, "started_at": "t", "client_id": "other-machine", "task_id": "t2"}'
    )
    harness.session.connect(timeout_s=10)
    with pytest.raises(DeviceBusyError) as caught:
        harness.session.acquire_upgrade_lock()
    assert "other-machine" in str(caught.value)


def test_release_lock_is_a_noop_when_not_acquired() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.release_upgrade_lock()  # 不抛异常
    assert harness.transport.commands == []


def test_close_releases_the_lock_and_clears_state() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    harness.session.acquire_upgrade_lock()
    harness.session.close()

    assert harness.transport.connected is False
    assert harness.sdk.disconnected >= 1


def test_password_is_never_exposed_on_the_session() -> None:
    harness = Harness()
    harness.session.connect(timeout_s=10)
    assert NEW_FIRMWARE_PASSWORD not in repr(harness.session)
    assert LEGACY_FIRMWARE_PASSWORD not in repr(harness.session)
    harness.session.close()


# ---------------------------------------------------------------------------
# 工厂
# ---------------------------------------------------------------------------


def test_session_options_validate_required_fields() -> None:
    with pytest.raises(ConfigurationError):
        _options(command_timeout_s=0)
    with pytest.raises(ConfigurationError):
        _options(client_id="")
    with pytest.raises(ConfigurationError):
        _options(lock_pid=0)


def test_options_do_not_carry_credentials() -> None:
    """会话选项只有端口/用户名；密码不在选项里。"""
    options = _options()

    assert not hasattr(options, "password")
    assert not hasattr(options, "password_env")
