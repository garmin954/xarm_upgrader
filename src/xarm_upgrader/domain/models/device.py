"""设备身份与版本快照。"""

from __future__ import annotations

from dataclasses import dataclass

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.version import Version


@dataclass(frozen=True, slots=True)
class DeviceInfo:
    """任何写操作前必须校验的身份数据。"""

    ip: str
    arm_sn: str
    arm_model: ArmModel
    controller_sn: str
    controller_model: ControllerModel
    architecture: Architecture
    axis_count: int
    device_type: int | None = None


@dataclass(frozen=True, slots=True)
class AxisVersion:
    """单个伺服轴的版本；缺失的轴会被省略。"""

    axis: int
    version: Version


@dataclass(frozen=True, slots=True)
class DeviceVersions:
    """某一时刻从设备读取的全部模块版本。"""

    firmware: Version | None = None
    studio: Version | None = None
    servo: tuple[AxisVersion, ...] = ()
    end_io: Version | None = None
    safe: Version | None = None
    pwr: Version | None = None

    def single_item_version(self, item: UpgradeItemType) -> Version | None:
        """返回单值模块的版本。

        Servo 为多轴模块，刻意排除；请改用 servo 元组。
        """
        if item is UpgradeItemType.SERVO:
            msg = "servo versions are multi-axis; use the servo tuple"
            raise ValueError(msg)
        return {
            UpgradeItemType.FIRMWARE: self.firmware,
            UpgradeItemType.STUDIO: self.studio,
            UpgradeItemType.END_IO: self.end_io,
            UpgradeItemType.SAFE: self.safe,
            UpgradeItemType.PWR: self.pwr,
        }[item]


@dataclass(frozen=True, slots=True)
class VersionReadResult:
    """一次版本读取的结果与警告。"""

    versions: DeviceVersions
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ControllerStatus:
    """控制器当前状态；用于临时使能前的安全检查与回读确认。"""

    state: int
    mode: int
    error_code: int
    warn_code: int
