"""Device identity and version snapshots."""

from __future__ import annotations

from dataclasses import dataclass

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.version import Version


@dataclass(frozen=True, slots=True)
class DeviceInfo:
    """Identity data required before any write operation is allowed."""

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
    """Version of one servo axis; missing axes are omitted."""

    axis: int
    version: Version


@dataclass(frozen=True, slots=True)
class DeviceVersions:
    """All module versions read from a device at one point in time."""

    firmware: Version | None = None
    studio: Version | None = None
    servo: tuple[AxisVersion, ...] = ()
    end_io: Version | None = None
    safe: Version | None = None
    pwr: Version | None = None

    def single_item_version(self, item: UpgradeItemType) -> Version | None:
        """Return the version for a single-valued module.

        Servo is intentionally excluded because it is multi-axis.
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
