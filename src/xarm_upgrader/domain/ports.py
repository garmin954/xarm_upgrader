"""Protocols that isolate the domain and application from concrete I/O."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions


class DeviceSession(Protocol):
    """One connected controller.

    Implementations live in ``devices`` and adapt SSH/SFTP/SDK details. The
    application never touches a third-party device library directly.
    """

    @property
    def ip(self) -> str: ...

    def connect(self, timeout_s: float) -> None: ...

    def close(self) -> None: ...

    def read_identity(self) -> DeviceInfo: ...

    def read_architecture(self) -> Architecture: ...

    def read_versions(self) -> DeviceVersions: ...

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        """读取各关节电机的使能状态；``True`` 表示使能。

        返回顺序固定为轴 1..N。驱动板烧写会停止控制器服务并切换串口驱动，
        生产要求烧写前机械臂处于**断使能**状态；烧写器用本方法做前置校验。
        """
        ...

    def read_strict_versions(self) -> DeviceVersions:
        """读取全部版本；任何一项（含 Studio）失败都抛异常。

        重启后复检必须用这个：此时不能把读取失败当作"无需升级"。
        """
        ...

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

    def reboot(self) -> None: ...

    def wait_until_ready(self, timeout_s: float) -> bool: ...

    def acquire_upgrade_lock(self) -> None: ...

    def release_upgrade_lock(self) -> None: ...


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

        真机读取身份后窗口会关闭；预检 CO0 辅助在身份读取后调用本方法。
        实现必须用回读确认两个电平，且不得改变 ``restore()`` 保存的原值。
        """
        ...

    def restore(self) -> None:
        """恢复 CO0 原值；失败时抛 ``UpgradeError``。"""
        ...


__all__ = ["CancellationCheck", "DeviceSession", "VerificationOutputControl"]
