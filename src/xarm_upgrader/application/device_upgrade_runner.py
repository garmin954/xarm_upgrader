"""Serialize module execution for one device."""

from __future__ import annotations

from collections.abc import Iterable

from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import UpgradeNotImplementedError
from xarm_upgrader.domain.models.results import DeviceUpgradeResult
from xarm_upgrader.domain.policies.ordering import UPGRADE_ORDER
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.upgrades.base import BaseUpgrader


class DeviceUpgradeRunner:
    """Runs enabled modules in the fixed order, one at a time."""

    def __init__(self, upgraders: Iterable[BaseUpgrader]) -> None:
        by_item: dict[UpgradeItemType, BaseUpgrader] = {}
        for upgrader in upgraders:
            if upgrader.item in by_item:
                raise ValueError(f"duplicate upgrader for {upgrader.item.value}")
            by_item[upgrader.item] = upgrader
        missing = [item.value for item in UPGRADE_ORDER if item not in by_item]
        if missing:
            raise ValueError(f"missing upgraders: {', '.join(missing)}")
        self._upgraders = tuple(by_item[item] for item in UPGRADE_ORDER)

    def run(self, session: DeviceSession, request: BatchRequest) -> DeviceUpgradeResult:
        """Execute the plan; implemented with the plan in Phase 5."""
        raise UpgradeNotImplementedError(
            "per-device module execution is not implemented in the Phase 1 skeleton",
            stage="upgrading",
        )
