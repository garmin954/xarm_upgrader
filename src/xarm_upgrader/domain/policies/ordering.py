"""模块固定顺序与顺序校验。"""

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
    """按固定的安全关键顺序返回启用项。

    配置只能启停模块，不能改变顺序；重复或未知项属于配置错误。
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
