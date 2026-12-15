"""xArm 控制器设备会话：把 SSH、SDK、身份/版本读取与设备锁串成 ``DeviceSession``。

Application 只看到 ``DeviceSession`` 协议，不接触 paramiko、socket 或 SDK。
每台设备一个独立会话，不共享 SDK 实例或 SSH 连接；架构必须通过 ``uname -m``
单独读取，不能从型号推断；重启后会话失效，写操作一律拒绝直到重新连接；
会话只做单次尝试、不重试；密码只在连接时短暂持有，``repr`` 不含密码。
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from xarm_upgrader.devices.lock import (
    DEFAULT_LOCK_PATH,
    UpgradeLock,
    validate_lock_path,
)
from xarm_upgrader.devices.sdk.adapter import XArmSdkAdapter
from xarm_upgrader.devices.xarm_controller.architecture import read_architecture
from xarm_upgrader.devices.xarm_controller.identity import read_controller_identity
from xarm_upgrader.devices.xarm_controller.studio_ws import (
    STUDIO_WS_PORT,
    read_studio_version,
)
from xarm_upgrader.devices.xarm_controller.verification_output import Co0VerificationOutput
from xarm_upgrader.devices.xarm_controller.version_reader import (
    XArmControllerVersionReader,
)
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import (
    ConfigurationError,
    DeviceControlError,
    DeviceIdentityError,
    DeviceReadError,
    RemoteCommandError,
    UpgradeError,
)
from xarm_upgrader.domain.exceptions import ConnectionError as DeviceConnectionError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import (
    ControllerStatus,
    DeviceInfo,
    DeviceVersions,
    VersionReadResult,
)
from xarm_upgrader.domain.models.lock import LockEvaluation, LockRecord
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.infrastructure.network.reconnect import wait_until_ready
from xarm_upgrader.infrastructure.ssh.command import SshCommandRunner
from xarm_upgrader.infrastructure.ssh.credentials import (
    is_new_firmware,
    resolve_password,
)
from xarm_upgrader.infrastructure.ssh.transport import SshTransport
from xarm_upgrader.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter

#: 重连轮询间隔。设备重启通常需要数十秒，5 秒粒度足够且不会造成压力。
_RECONNECT_POLL_INTERVAL_S = 5.0
#: 命令探测 ``true`` 的固定写法；用于确认 SSH 会话可用。
SSH_PROBE_COMMAND = "true"
#: 内核启动标识；重启后必然变化，用于区分"重启很快"与"从未重启"。
BOOT_ID_COMMAND = "cat /proc/sys/kernel/random/boot_id"
#: SDK 连接使用的控制端口（xArm TCP 控制口）。
SDK_CONTROL_PORT = 502


class SdkFactory(Protocol):
    """创建 SDK 连接对象。真实实现延迟导入 ``xarm``。"""

    def __call__(self, ip: str) -> Any: ...


@dataclass(frozen=True, slots=True)
class SessionOptions:
    """会话的全部可配置项。

    密码不在这里：两代固件的固定密码由 ``credentials.resolve_password``
    按 18330 探测结果选择。
    """

    ssh_port: int = 22
    username: str = "uf"
    command_timeout_s: float = 60.0
    transfer_timeout_s: float = 60.0
    lock_path: str = DEFAULT_LOCK_PATH
    #: 客户端标识，写入锁记录，用于区分不同机器上的同名 PID。
    client_id: str = ""
    #: 本次升级任务 ID，写入锁记录。
    task_id: str = ""
    #: 写入锁记录的**本机** PID。默认当前进程。
    lock_pid: int = 0
    #: 判断本机 PID 是否存活；默认用 ``os.kill(pid, 0)``。
    is_pid_alive: Callable[[int], bool] | None = None

    def __post_init__(self) -> None:
        if self.ssh_port <= 0 or self.ssh_port > 65535:
            raise ConfigurationError(
                f"ssh port must be 1..65535, got {self.ssh_port}",
                stage="session",
            )
        if not self.username.strip():
            raise ConfigurationError("ssh username must not be empty", stage="session")
        for name, value in (
            ("command_timeout_s", self.command_timeout_s),
            ("transfer_timeout_s", self.transfer_timeout_s),
        ):
            if value <= 0:
                raise ConfigurationError(
                    f"{name} must be positive, got {value}",
                    stage="session",
                )
        if not self.client_id.strip():
            raise ConfigurationError(
                "client_id is required for the device lock; it identifies which "
                "machine owns the pid recorded in the lock",
                stage="session",
            )
        if not self.task_id.strip():
            raise ConfigurationError("task_id must not be empty", stage="session")
        if self.lock_pid <= 0:
            raise ConfigurationError(
                f"lock_pid must be a positive integer, got {self.lock_pid}",
                stage="session",
            )
        validate_lock_path(self.lock_path)


def default_sdk_factory(ip: str) -> Any:
    """延迟导入 xArm SDK 并创建一个未连接的 ``XArmAPI`` 实例。

    不用 ``do_not_open=False`` 让构造函数直接连接：那样无法注入超时，也
    无法把连接错误统一包装。这里显式 ``do_not_open=True``，由会话调用
    ``connect()``。

    SDK 是可选依赖；缺失时抛 ``DeviceConnectionError`` 而不是
    ``ImportError``，让上层只处理一种异常族。
    """
    try:
        from xarm.wrapper import XArmAPI  # type: ignore[import-untyped]
    except ImportError as exc:  # pragma: no cover - 依赖安装后不可达
        raise DeviceConnectionError(
            "xarm SDK is required for device sessions; install the 'device' extra",
            stage="sdk",
            cause=exc,
        ) from exc
    return XArmAPI(
        ip,
        do_not_open=True,
        check_robot_sn=True,
        check_is_ready=False,
        default_linear_track_baud=0,
    )


def _default_is_pid_alive(pid: int) -> bool:
    """判断本机 PID 是否存活。

    仅用于判定本工具自己记录的锁。``os.kill(pid, 0)`` 在进程存在但属于
    其他用户时会抛 ``PermissionError``——那也是"存在"，返回 ``True``。
    """
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class XArmControllerSession:
    """一台 xArm 控制器（当前为 Lite6/DG1000）的会话。"""

    def __init__(
        self,
        *,
        ip: str,
        options: SessionOptions,
        transport_factory: Callable[[], SshTransport],
        sdk_factory: SdkFactory = default_sdk_factory,
        identity_reader: Callable[[XArmSdkAdapter, Architecture], DeviceInfo] | None = None,
        version_reader: Callable[..., VersionReadResult] | None = None,
        version_items: Collection[UpgradeItemType] | None = None,
        studio_reader: Callable[[], Version] | None = None,
        new_firmware_probe: Callable[[], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        if not ip.strip():
            raise ConfigurationError("device ip must not be empty", stage="session")
        self._ip = ip
        self._options = options
        self._transport_factory = transport_factory
        self._sdk_factory = sdk_factory
        self._identity_reader = identity_reader or (
            lambda adapter, architecture: read_controller_identity(
                adapter, ip=ip, architecture=architecture
            )
        )
        self._version_reader = version_reader
        #: 版本读取范围：只读已启用模块的版本。``None`` 表示读取全部，
        #: 供未经过工厂构造的调用方使用。
        self._version_items = None if version_items is None else frozenset(version_items)
        self._studio_reader = studio_reader or (
            lambda: read_studio_version(ip, timeout_s=options.command_timeout_s)
        )
        self._probe_new_firmware = new_firmware_probe or (
            lambda: is_new_firmware(ip, timeout_s=min(3.0, options.command_timeout_s))
        )
        self._clock = clock
        self._sleep = sleep
        self._reporter = reporter

        self._transport: SshTransport | None = None
        self._runner: SshCommandRunner | None = None
        self._sdk: Any = None
        self._adapter: XArmSdkAdapter | None = None
        self._architecture: Architecture | None = None
        self._identity: DeviceInfo | None = None
        self._lock: UpgradeLock | None = None
        self._lock_record: LockRecord | None = None
        #: 重启前的内核 boot_id；恢复时必须变化，否则视为"从未重启"。
        self._boot_id_before_reboot: str | None = None
        #: 重启前释放锁失败时记录异常，供编排层写进结果；不阻止重启。
        self._lock_release_error: BaseException | None = None
        #: 重启前释放失败的锁记录；重连成功后按同一记录重试删除。
        self._lock_release_pending: LockRecord | None = None

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        """不暴露密码；传输层自己持有密码，会话只记录 IP 与连接状态。"""
        state = "connected" if self._transport is not None else "disconnected"
        return f"XArmControllerSession(ip={self._ip!r}, state={state!r})"

    @property
    def ip(self) -> str:
        return self._ip

    @property
    def lock_release_error(self) -> BaseException | None:
        """重启前释放锁失败时记录的异常；编排层据此写进结果，不静默丢弃。

        锁残留不会阻止重启，但操作员必须知道设备上还留着一把锁——否则下次
        升级会被 ``STALE`` 阻断且不知道为什么。
        """
        return self._lock_release_error

    def connect(self, timeout_s: float) -> None:
        """建立 SSH 与 SDK 连接。

        两次连接的先后：先 SSH（廉价、可用于读架构与执行命令），再 SDK。
        SDK 连接失败时关闭 SSH，不留半连接。
        """
        if timeout_s <= 0:
            raise ConfigurationError(
                f"connect timeout must be positive, got {timeout_s}",
                stage="session",
            )
        self.close()

        password = resolve_password(new_firmware=self._probe_new_firmware())
        transport = self._transport_factory()
        try:
            transport.connect(
                host=self._ip,
                port=self._options.ssh_port,
                username=self._options.username,
                password=password,
                timeout_s=timeout_s,
            )
        except DeviceConnectionError:
            transport.close()
            raise
        except (OSError, EOFError, TimeoutError) as exc:
            transport.close()
            raise DeviceConnectionError(
                f"SSH connection to {self._ip}:{self._options.ssh_port} failed: {exc}",
                stage="session",
                cause=exc,
            ) from exc

        self._transport = transport
        self._runner = SshCommandRunner(transport)
        self._lock = UpgradeLock(
            path=self._options.lock_path,
            run=self._run_lock_command,
            write_text=self._upload_text,
            is_pid_alive=self._options.is_pid_alive or _default_is_pid_alive,
            client_id=self._options.client_id,
        )
        self._retry_pending_lock_release()
        self._connect_sdk(timeout_s)

    def _connect_sdk(self, timeout_s: float) -> None:
        """建立 SDK 控制连接；失败时回滚 SSH。"""
        sdk = self._sdk_factory(self._ip)
        try:
            sdk.connect(port=self._ip, timeout=timeout_s)
        except Exception as exc:
            _close_quietly(sdk)
            self._transport = None
            self._runner = None
            self._lock = None
            self._sdk = None
            raise DeviceConnectionError(
                f"xArm SDK could not connect to {self._ip}: {exc}",
                stage="sdk",
                cause=exc,
            ) from exc
        self._sdk = sdk
        self._adapter = XArmSdkAdapter(sdk)

    def close(self) -> None:
        """关闭 SDK 与 SSH；尽力释放锁，但不掩盖先前异常。"""
        lock_error: UpgradeError | None = None
        if self._lock is not None and self._lock_record is not None:
            try:
                self._lock.release(self._lock_record)
            except UpgradeError as exc:  # 锁释放失败要上报，但不能中断其他关闭动作
                lock_error = exc
            finally:
                self._lock_record = None

        _close_quietly(self._sdk)
        self._sdk = None
        self._adapter = None

        if self._transport is not None:
            self._transport.close()
        self._transport = None
        self._runner = None
        self._lock = None
        self._architecture = None
        self._identity = None

        if lock_error is not None:
            raise lock_error

    # ------------------------------------------------------------------
    # 只读
    # ------------------------------------------------------------------

    def read_architecture(self) -> Architecture:
        """执行 ``uname -m`` 读取架构，并与 18330 探测交叉校验。

        18330 有响应说明是新固件（ARM 控制器）；此时 ``uname -m`` 若报
        x86_64 则两者矛盾，阻断。反过来无响应不能推断 x86（老固件的 ARM
        控制器同样没有该服务）。

        命令执行留在会话内（需要 SSH 超时与退出码），解析与交叉校验只在
        ``architecture.read_architecture`` 实现一次，避免同一条安全规则
        出现两个错误码。
        """

        def _run_uname(command: str) -> str:
            result = self._require_runner().run(
                command,
                timeout_s=self._options.command_timeout_s,
            )
            if not result.succeeded:
                raise DeviceReadError(
                    f"uname -m failed with exit status {result.exit_status}",
                    stage="architecture",
                )
            return result.stdout

        architecture = read_architecture(
            _run_uname,
            new_firmware_probe=self._probe_new_firmware,
        )
        self._architecture = architecture
        return architecture

    def read_identity(self) -> DeviceInfo:
        """读取身份；必须已经读过架构。

        身份读取器会拿到架构，并自行完成 SN/机型/控制器型号校验。这里额外
        校验返回快照的架构与 ``uname -m`` 一致——两个来源不一致说明设备状态
        自相矛盾，不能任选其一。
        """
        if self._identity is not None:
            return self._identity
        if self._architecture is None:
            raise DeviceReadError(
                "read_architecture() must be called before read_identity()",
                stage="identity",
            )
        adapter = self._require_adapter()
        device = self._identity_reader(adapter, self._architecture)
        if device.architecture is not self._architecture:
            raise DeviceIdentityError(
                f"device identity reports {device.architecture.value} but uname -m "
                f"reported {self._architecture.value}; refusing to continue",
                stage="identity",
            )
        self._identity = device
        return device

    def read_versions(self) -> DeviceVersions:
        """读取范围内版本；Studio 失败只记 warning。"""
        result = self._read_versions(strict=False)
        for warning in result.warnings:
            self._reporter.for_device(self._ip).warning("version read warning: %s", warning)
        return result.versions

    def read_end_io_version(self) -> Version:
        """只读末端版本，不触发 servo/safe/pwr 读取。

        供末端板烧写的 Boot ID 判定和故障恢复路径使用：控制器处于 not ready
        时整包版本读取会失败，但 ``get_tgpio_version`` 仍可能可读。
        """
        return self._require_adapter().read_end_io_version()

    def read_all_versions(self, *, include_studio: bool = True) -> VersionReadResult:
        """读取全部六类版本，不受配置启用模块范围限制。

        Studio 失败只记 warning 并保留在结果的 warnings 中；SDK 版本失败
        直接抛 ``DeviceReadError``。``include_studio=False`` 时跳过 Studio，
        供 CO0 辅助后的轮询使用，避免重复建立 WebSocket 连接。
        """
        adapter = self._require_adapter()
        studio_reader = self._studio_reader if include_studio else None
        if self._version_reader is not None:
            result = self._version_reader(
                adapter,
                studio_reader=studio_reader,
                strict=False,
            )
        else:
            result = XArmControllerVersionReader(adapter, items=None).read(
                studio_reader=studio_reader,
                strict=False,
            )
        for warning in result.warnings:
            self._reporter.for_device(self._ip).warning("version read warning: %s", warning)
        return result

    def read_studio_version(self) -> Version:
        """通过 Studio WebSocket 读取 Studio 版本。"""
        return self._studio_reader()

    def read_controller_status(self) -> ControllerStatus:
        """读取控制器 state/mode/error_code/warn_code。"""
        return self._require_adapter().read_controller_status()

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        """读取轴 1..N 的电机使能状态；``True`` 表示使能。

        数据来自 SDK 的 rich 状态上报。驱动板烧写前必须确认全部断使能，
        否则烧写会失败；读取失败按错误返回，不能默认成断使能。
        """
        return self._require_adapter().read_motor_enable_states()

    def read_strict_versions(self) -> DeviceVersions:
        """读取范围内版本，任何一项（含 Studio）失败都抛异常。

        用于重启后复检：此时不能把读取失败当作"无需升级"。严格策略由
        ``XArmControllerVersionReader.read(strict=True)`` 实现，本方法只做
        委托，错误族统一为 ``DeviceReadError``。
        """
        return self._read_versions(strict=True).versions

    @property
    def verification_output(self) -> Co0VerificationOutput:
        """复检用的 CO0 临时输出控制；只由 ``VerificationService`` 使用。

        该对象不使能电机、不调用运动接口；置高 CO0 后读取版本，结束后恢复。
        """
        if self._sdk is None:
            raise DeviceConnectionError(
                f"xArm SDK session for {self._ip} is not connected",
                stage="verification-co0",
            )
        return Co0VerificationOutput(self._sdk)

    def _read_versions(self, *, strict: bool) -> VersionReadResult:
        adapter = self._require_adapter()
        if self._version_reader is not None:
            return self._version_reader(
                adapter,
                studio_reader=self._studio_reader,
                strict=strict,
            )
        return _default_version_reader(
            adapter,
            studio_reader=self._studio_reader,
            version_items=self._version_items,
            strict=strict,
        )

    # ------------------------------------------------------------------
    # 写操作 / 传输
    # ------------------------------------------------------------------

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        """执行一条远程命令；不因非零退出码抛异常。"""
        runner = self._require_runner()
        return runner.run(command, timeout_s=timeout_s, sudo=sudo)

    def set_motor_enable(self, enable: bool) -> None:
        """写入 ``motion_enable``；成功与否由调用方回读电机状态确认。"""
        self._call_sdk_writer("motion_enable", enable)

    def set_arm_mode(self, mode: int) -> None:
        """写入 ``set_mode``；成功与否由调用方回读控制器状态确认。"""
        self._call_sdk_writer("set_mode", mode)

    def set_arm_state(self, state: int) -> None:
        """写入 ``set_state``；成功与否由调用方回读控制器状态确认。"""
        self._call_sdk_writer("set_state", state)

    def _call_sdk_writer(self, method: str, *args: object) -> None:
        """调用 SDK 写方法；包装 SDK 不稳定异常为 ``DeviceControlError``。"""
        if self._sdk is None:
            raise DeviceConnectionError(
                f"xArm SDK session for {self._ip} is not connected",
                stage="version-assist",
            )
        writer = getattr(self._sdk, method, None)
        if not callable(writer):
            raise DeviceControlError(
                f"xArm SDK does not provide {method}",
                stage="version-assist",
            )
        try:
            writer(*args)
        except Exception as exc:
            raise DeviceControlError(
                f"xArm SDK {method} failed: {exc}",
                stage="version-assist",
                cause=exc,
            ) from exc

    def upload_file(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
    ) -> None:
        """上传文件；远端大小必须与本地一致（由传输层校验）。"""
        transport = self._require_transport()
        transport.upload(local_path, remote_path, timeout_s=timeout_s)

    def _upload_text(self, remote_path: str, payload: str) -> None:
        """把文本写入临时文件再上传；供设备锁使用。

        文本先落到本地临时文件，再走同一条 SFTP 上传路径——不拼 shell 命令，
        因此内容里的引号、换行都不会破坏任何东西。
        """
        import tempfile

        transport = self._require_transport()
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            suffix=".lock",
            delete=False,
        ) as handle:
            handle.write(payload)
            local = Path(handle.name)
        try:
            transport.upload(
                local,
                remote_path,
                timeout_s=self._options.transfer_timeout_s,
            )
        finally:
            local.unlink(missing_ok=True)

    # ------------------------------------------------------------------
    # 重启与重连
    # ------------------------------------------------------------------

    def reboot(self) -> None:
        """下发一次 ``sudo reboot``，然后使会话失效。

        设备重启会断开 SSH，命令可能拿不到返回码；连接类异常视为预期，其它
        异常照常抛出。重启前先释放设备锁，否则锁会留在设备上；释放失败不阻止
        重启。会话必须失效，``wait_until_ready()`` 才能重新连接并区分“重启很快”
        与“从未重启”。
        """
        try:
            self._boot_id_before_reboot = self._read_boot_id()
        except (DeviceConnectionError, RemoteCommandError, OSError, EOFError, TimeoutError):
            self._boot_id_before_reboot = None
        try:
            self._release_lock_before_reboot()
        finally:
            try:
                if self._runner is not None:
                    # 必须走 sudo=True：传输层把密码写入 stdin；直接执行
                    # 字符串 "sudo reboot" 不会注入密码，命令会静默失败。
                    self._runner.run(
                        "reboot",
                        timeout_s=self._options.command_timeout_s,
                        sudo=True,
                    )
            except (
                DeviceConnectionError,
                RemoteCommandError,
                OSError,
                EOFError,
                TimeoutError,
            ):
                # 重启会主动断开 SSH；传输层在拿不到退出码时抛
                # RemoteCommandError，也属于预期断连。
                pass
            finally:
                self._drop_session_state()

    def _read_boot_id(self) -> str | None:
        """读取内核 boot_id；读取失败返回 ``None``，不阻断重启流程。"""
        if self._runner is None:
            return None
        try:
            result = self._runner.run(
                BOOT_ID_COMMAND,
                timeout_s=min(10.0, self._options.command_timeout_s),
            )
        except (DeviceConnectionError, RemoteCommandError, OSError, EOFError, TimeoutError):
            return None
        if not result.succeeded:
            return None
        value = result.stdout.strip()
        return value or None

    def _release_lock_before_reboot(self) -> None:
        """尽力释放锁；失败时保留记录供重连后重试，不阻止重启。"""
        if self._lock is None or self._lock_record is None:
            return
        record = self._lock_record
        try:
            self._lock.release(record)
        except (DeviceConnectionError, OSError, EOFError, TimeoutError) as exc:
            self._lock_release_error = exc
            self._lock_release_pending = record
        except UpgradeError as exc:
            self._lock_release_error = exc
            self._lock_release_pending = record
        else:
            self._lock_record = None

    def _retry_pending_lock_release(self) -> None:
        """重连后按保留的锁记录重试删除；成功则清除错误状态。"""
        record = self._lock_release_pending
        if record is None or self._lock is None:
            return
        try:
            self._lock.release(record)
        except (DeviceConnectionError, OSError, EOFError, TimeoutError) as exc:
            self._lock_release_error = exc
            return
        except UpgradeError as exc:
            self._lock_release_error = exc
            return
        self._lock_release_pending = None
        self._lock_release_error = None

    def _run_lock_command(self, command: str) -> str:
        """执行锁操作命令；非零退出码必须显式失败，不能当成成功。"""
        result = self.execute_command(
            command,
            timeout_s=self._options.command_timeout_s,
            sudo=True,
        )
        if not result.succeeded:
            raise RemoteCommandError(
                f"device lock command failed with exit status {result.exit_status}",
                stage="lock",
            )
        return result.stdout

    def _drop_session_state(self) -> None:
        """丢弃 SDK、SSH 与全部缓存状态；供 ``reboot()`` 与 ``close()`` 复用。"""
        _close_quietly(self._sdk)
        self._sdk = None
        self._adapter = None
        if self._transport is not None:
            self._transport.close()
        self._transport = None
        self._runner = None
        self._lock = None
        self._lock_record = None
        self._architecture = None
        self._identity = None

    def wait_until_ready(self, timeout_s: float) -> bool:
        """等待设备恢复，并在成功后重建 SSH 与 SDK 连接。

        探测顺序为 TCP 22 → SSH → 18333 → SDK。前一项通过后才检查后一项；
        任一失败则下一轮从第一项重来。探测不发送任何写命令。

        若重启前成功读到内核 ``boot_id``，恢复时必须看到它发生变化；否则
        说明设备从未真正重启（例如 ``sudo`` 失败），本方法返回 ``False``。
        这样可避免"设备还活着就当作已恢复"的假成功。
        """
        if timeout_s <= 0:
            raise ConfigurationError(
                f"reconnect timeout must be positive, got {timeout_s}",
                stage="session",
            )

        # 本次等待消费重启前记录的 boot_id；无论成功失败都不留到下一次。
        expected_boot_id = self._boot_id_before_reboot
        self._boot_id_before_reboot = None

        def _tcp() -> bool:
            from xarm_upgrader.infrastructure.network.reconnect import tcp_port_open

            return tcp_port_open(
                self._ip,
                self._options.ssh_port,
                timeout_s=min(5.0, timeout_s),
            )

        def _ssh() -> bool:
            try:
                return self._probe_ssh(expected_boot_id=expected_boot_id)
            except (
                DeviceConnectionError,
                RemoteCommandError,
                OSError,
                EOFError,
                TimeoutError,
            ):
                return False

        def _studio() -> bool:
            from xarm_upgrader.infrastructure.network.reconnect import tcp_port_open

            return tcp_port_open(
                self._ip,
                STUDIO_WS_PORT,
                timeout_s=min(5.0, timeout_s),
            )

        report = wait_until_ready(
            (
                ("tcp", _tcp),
                ("ssh", _ssh),
                ("studio", _studio),
            ),
            timeout_s=timeout_s,
            poll_interval_s=min(_RECONNECT_POLL_INTERVAL_S, timeout_s),
            clock=self._clock,
            sleep=self._sleep,
        )
        if not report.ready:
            self._reporter.for_device(self._ip, "reboot").warning(
                "reconnect failed after %.1fs (%d attempt(s), last probe=%s)",
                report.waited_s,
                report.attempts,
                report.failed_probe or "-",
            )
            return False
        if report.attempts > 1:
            self._reporter.for_device(self._ip, "reboot").info(
                "reconnect ready after %.1fs (%d attempt(s))",
                report.waited_s,
                report.attempts,
            )

        try:
            self.connect(timeout_s=min(10.0, timeout_s))
        except (
            DeviceConnectionError,
            RemoteCommandError,
            OSError,
            EOFError,
            TimeoutError,
        ):
            # 端口探测通过不代表 SSH/SDK 已稳定；连接阶段仍可能断开。
            return False

        if expected_boot_id is not None:
            current_boot_id = self._read_boot_id()
            if current_boot_id is None or current_boot_id == expected_boot_id:
                # 读不到或未变化都说明无法证明设备重启过，不能当作恢复。
                self.close()
                return False
        return True

    def _probe_ssh(self, *, expected_boot_id: str | None = None) -> bool:
        """用一次性 SSH 会话探测；必要时同时校验 boot_id 已变化。"""
        password = resolve_password(new_firmware=self._probe_new_firmware())
        transport = self._transport_factory()
        try:
            transport.connect(
                host=self._ip,
                port=self._options.ssh_port,
                username=self._options.username,
                password=password,
                timeout_s=min(10.0, self._options.command_timeout_s),
            )
            command = BOOT_ID_COMMAND if expected_boot_id is not None else SSH_PROBE_COMMAND
            result = transport.execute(
                command,
                timeout_s=min(10.0, self._options.command_timeout_s),
            )
            if not result.succeeded:
                return False
            if expected_boot_id is None:
                return True
            current_boot_id = result.stdout.strip()
            return bool(current_boot_id) and current_boot_id != expected_boot_id
        finally:
            transport.close()

    # ------------------------------------------------------------------
    # 设备锁
    # ------------------------------------------------------------------

    def acquire_upgrade_lock(self) -> None:
        """获取设备锁；已被占用（含跨客户端、残留、内容损坏）时抛异常。"""
        lock = self._require_lock()
        record = LockRecord(
            pid=self._options.lock_pid,
            started_at=_utc_now(self._clock),
            client_id=self._options.client_id,
            task_id=self._options.task_id,
        )
        lock.acquire(record)
        self._lock_record = record

    def release_upgrade_lock(self) -> None:
        """释放本次会话持有的锁；未持有则什么都不做。"""
        if self._lock is None or self._lock_record is None:
            return
        record = self._lock_record
        self._lock.release(record)
        self._lock_record = None

    def inspect_upgrade_lock(self) -> LockEvaluation:
        """读取并判定当前设备锁状态，不执行写入。"""
        return self._require_lock().inspect()

    def remove_stale_upgrade_lock(self, expected: LockRecord) -> None:
        """仅在当前锁仍是给定 ``STALE`` 记录时删除。"""
        self._require_lock().remove_stale(expected)

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _require_transport(self) -> SshTransport:
        if self._transport is None:
            raise DeviceConnectionError(
                f"device session for {self._ip} is not connected",
                stage="session",
            )
        return self._transport

    def _require_runner(self) -> SshCommandRunner:
        if self._runner is None:
            raise DeviceConnectionError(
                f"device session for {self._ip} is not connected",
                stage="session",
            )
        return self._runner

    def _require_adapter(self) -> XArmSdkAdapter:
        if self._adapter is None:
            raise DeviceConnectionError(
                f"xArm SDK session for {self._ip} is not connected",
                stage="session",
            )
        return self._adapter

    def _require_lock(self) -> UpgradeLock:
        if self._lock is None:
            raise DeviceConnectionError(
                f"device session for {self._ip} is not connected",
                stage="session",
            )
        return self._lock


def _default_version_reader(
    adapter: XArmSdkAdapter,
    *,
    studio_reader: Callable[[], Version] | None = None,
    version_items: Collection[UpgradeItemType] | None = None,
    strict: bool = False,
) -> VersionReadResult:
    return XArmControllerVersionReader(adapter, items=version_items).read(
        studio_reader=studio_reader,
        strict=strict,
    )


def _close_quietly(target: Any) -> None:
    """尽力关闭；不掩盖此前发生的升级错误。

    SDK 用 ``disconnect()``，传输层用 ``close()``；两者都缺失或失败时静默
    忽略——关闭失败不应遮蔽真正的升级错误。
    """
    if target is None:
        return
    with contextlib.suppress(AttributeError, OSError, EOFError):
        target.disconnect()
        return
    with contextlib.suppress(AttributeError, OSError, EOFError):
        target.close()


def _utc_now(clock: Callable[[], float]) -> str:
    """当前 UTC 时间（ISO 8601，秒精度）。

    ``clock`` 仅为注入时钟保留，实际写入墙钟时间，便于人工排查。
    """
    import datetime

    del clock  # 记录墙钟时间更有诊断价值，与 monotonic 时钟无关
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


__all__ = [
    "BOOT_ID_COMMAND",
    "SDK_CONTROL_PORT",
    "SSH_PROBE_COMMAND",
    "SessionOptions",
    "XArmControllerSession",
    "default_sdk_factory",
]
