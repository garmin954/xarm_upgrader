"""Upgrader registry built in the fixed safety-critical order."""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.policies.ordering import UPGRADE_ORDER
from xarm_upgrader.upgrades.base import BaseUpgrader
from xarm_upgrader.upgrades.drivers.end_io import EndIOUpgrader
from xarm_upgrader.upgrades.drivers.pwr import PwrUpgrader
from xarm_upgrader.upgrades.drivers.safe import SafeUpgrader
from xarm_upgrader.upgrades.drivers.servo import ServoUpgrader
from xarm_upgrader.upgrades.firmware import FirmwareUpgrader
from xarm_upgrader.upgrades.studio import StudioUpgrader

_UPGRADER_TYPES: dict[UpgradeItemType, type[BaseUpgrader]] = {
    UpgradeItemType.FIRMWARE: FirmwareUpgrader,
    UpgradeItemType.STUDIO: StudioUpgrader,
    UpgradeItemType.SERVO: ServoUpgrader,
    UpgradeItemType.END_IO: EndIOUpgrader,
    UpgradeItemType.SAFE: SafeUpgrader,
    UpgradeItemType.PWR: PwrUpgrader,
}


def create_upgraders() -> tuple[BaseUpgrader, ...]:
    """Instantiate every upgrader in the immutable fixed order."""
    return tuple(_UPGRADER_TYPES[item]() for item in UPGRADE_ORDER)
