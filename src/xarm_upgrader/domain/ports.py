"""将领域层与应用层同具体 I/O 隔离的协议。"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import (
    ControllerStatus,
    DeviceInfo,
    DeviceVersions,
    VersionReadResult,
)
from xarm_upgrader.domain.models.lock import LockEvaluation, LockRecord
from xarm_upgrader.domain.models.version import Version


class VerificationOutputControl(Protocol):
    """重启后复检期间临时把 CO0 置高，让 servo/end_io 版本可读。

    实现必须保证：

    * 置高前读取并保存 CO0 原值；功能编号不是“通用输出”时拒绝写入；
    * 写入成功与否以回读为准，不能只看 SDK 返回码；
    * ``restore()`` 必须把 CO0 恢复到进入时的值，且可重复调用；
    * 不调用 ``motion_enable``、``set_mode``、``set_state`` 或任何运动接口。
    """

    def set_high(self) -> None:
        """保存 CO0 原值并置高；失败时抛 ``UpgradeError``。"""
        ...

    def reopen(self) -> None:
        """把 CO0 拉低再拉高，重新打开 servo/end_io 版本读取窗口。

        读取身份后窗口会关闭；预检 CO0 辅助在身份读取后调用本方法。
        实现必须用回读确认两个电平，且不得改变 ``restore()`` 保存的原值。
        """
        ...

    def restore(self) -> None:
        """恢复 CO0 原值；失败时抛 ``UpgradeError``。"""
        ...


class DeviceConnection(Protocol):
    """连接生命周期与设备标识。"""

    @property
    def ip(self) -> str: ...

    def connect(self, timeout_s: float) -> None: ...

    def close(self) -> None: ...


class DeviceIdentityReader(Protocol):
    """身份与架构读取。"""

    def read_identity(self) -> DeviceInfo: ...

    def read_architecture(self) -> Architecture: ...


class DeviceVersionReader(Protocol):
    """版本读取。"""

    def read_versions(self) -> DeviceVersions: ...

    def read_strict_versions(self) -> DeviceVersions:
        """读取全部版本；任何一项（含 Studio）失败都抛异常。

        重启后复检必须用这个：此时不能把读取失败当作“无需升级”。
        """
        ...


class MotorStateReader(Protocol):
    """关节电机使能状态读取。"""

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        """读取各关节电机的使能状态；``True`` 表示使能。

        返回顺序固定为轴 1..N。驱动板烧写会停止控制器服务并切换串口驱动，
        生产要求烧写前机械臂处于**断使能**状态；烧写器用本方法做前置校验。
        """
        ...


class DeviceReads(DeviceIdentityReader, DeviceVersionReader, MotorStateReader, Protocol):
    """组合后的只读能力；需要全部读取能力时使用。"""


class DeviceRemoteOperations(Protocol):
    """文件上传与远端命令执行。"""

    def upload_file(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
    ) -> None: ...

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult: ...


class DeviceRebootControl(Protocol):
    """整机重启与就绪等待。"""

    def reboot(self) -> None: ...

    def wait_until_ready(self, timeout_s: float) -> bool: ...


class UpgradeLockOwner(Protocol):
    """设备端升级锁。"""

    @property
    def lock_release_error(self) -> BaseException | None:
        """重启前释放锁失败时记录的异常；没有失败为 ``None``。"""
        ...

    def acquire_upgrade_lock(self) -> None: ...

    def release_upgrade_lock(self) -> None: ...

    def inspect_upgrade_lock(self) -> LockEvaluation:
        """读取并判定设备锁状态；不得写入。"""
        ...

    def remove_stale_upgrade_lock(self, expected: LockRecord) -> None:
        """仅在设备锁仍是给定的 ``STALE`` 记录时删除。"""
        ...


class VerificationOutputProvider(Protocol):
    """可选的 CO0 复检输出能力；没有该能力的会话返回 ``None``。"""

    @property
    def verification_output(self) -> VerificationOutputControl | None: ...


class VersionReadSession(
    DeviceConnection, DeviceVersionReader, VerificationOutputProvider, Protocol
):
    """重启后复检所需的窄会话：连接信息 + 版本读取 + 可选 CO0 输出。"""


class PreflightSession(
    VersionReadSession,
    DeviceIdentityReader,
    Protocol,
):
    """预检所需的窄会话：连接、身份、架构、版本与可选 CO0 输出。"""


class RebootableSession(DeviceConnection, DeviceRebootControl, Protocol):
    """整机重启所需的窄会话：连接信息 + 重启/等待。"""


class VersionSnapshotSession(
    DeviceConnection,
    DeviceIdentityReader,
    MotorStateReader,
    UpgradeLockOwner,
    VerificationOutputProvider,
    Protocol,
):
    """读取当前全部版本所需的会话能力。

    默认只读；仅当调用方显式确认临时使能时，才允许临时置高 CO0、使能机械臂、
    读取版本并在返回前恢复。
    """

    def read_all_versions(self, *, include_studio: bool = True) -> VersionReadResult:
        """读取全部六类版本，不受配置启用模块范围限制。"""
        ...

    def read_studio_version(self) -> Version:
        """通过 Studio WebSocket 读取 Studio 版本。"""
        ...

    def read_controller_status(self) -> ControllerStatus:
        """读取控制器 state/mode/error_code/warn_code。"""
        ...

    def set_motor_enable(self, enable: bool) -> None:
        """写入电机使能状态；结果由调用方回读确认。"""
        ...

    def set_arm_mode(self, mode: int) -> None:
        """写入控制器模式；结果由调用方回读确认。"""
        ...

    def set_arm_state(self, state: int) -> None:
        """写入控制器状态；结果由调用方回读确认。"""
        ...


class DeviceSession(
    DeviceConnection,
    DeviceReads,
    DeviceRemoteOperations,
    DeviceRebootControl,
    UpgradeLockOwner,
    VerificationOutputProvider,
    Protocol,
):
    """一台已连接的控制器。

    实现位于 ``devices``，负责适配 SSH/SFTP/SDK 细节；应用层不得直接接触
    第三方设备库。只需单项能力的调用方可依赖窄协议，而不必使用完整会话。
    """


__all__ = [
    "CancellationCheck",
    "DeviceConnection",
    "DeviceIdentityReader",
    "DeviceReads",
    "DeviceRebootControl",
    "DeviceRemoteOperations",
    "DeviceSession",
    "DeviceVersionReader",
    "MotorStateReader",
    "PreflightSession",
    "RebootableSession",
    "UpgradeLockOwner",
    "VerificationOutputControl",
    "VerificationOutputProvider",
    "VersionReadSession",
    "VersionSnapshotSession",
]
