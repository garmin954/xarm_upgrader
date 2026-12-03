"""Canonical module order and order validation."""

from __future__ import annotations

from collections.abc import Iterable

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import ConfigurationError

UPGRADE_ORDER: tuple[UpgradeItemType, ...] = (
    UpgradeItemType.FIRMWARE,
    UpgradeItemType.STUDIO,
    UpgradeItemType.SERVO,
    UpgradeItemType.END_IO,
    UpgradeItemType.SAFE,
    UpgradeItemType.PWR,
)


def canonical_order(items: Iterable[UpgradeItemType]) -> tuple[UpgradeItemType, ...]:
    """Return enabled items in the fixed safety-critical order.

    Configuration may only enable or disable modules; it can never reorder
    them. Duplicate or unknown entries are configuration errors.
    """
    requested = tuple(items)
    seen: set[UpgradeItemType] = set()
    for item in requested:
        if item not in UPGRADE_ORDER:
            msg = f"unknown upgrade item: {item!r}"
            raise ConfigurationError(msg, stage="configuration")
        if item in seen:
            msg = f"duplicate upgrade item: {item.value}"
            raise ConfigurationError(msg, stage="configuration")
        seen.add(item)
    return tuple(item for item in UPGRADE_ORDER if item in seen)
