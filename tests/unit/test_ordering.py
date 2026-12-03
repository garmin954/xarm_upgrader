"""Module ordering and registry tests."""

from __future__ import annotations

from typing import cast

import pytest

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import ConfigurationError, UpgradeNotImplementedError
from xarm_upgrader.domain.policies.ordering import UPGRADE_ORDER, canonical_order
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.upgrades.registry import create_upgraders


def test_canonical_order_ignores_input_order() -> None:
    requested = (
        UpgradeItemType.PWR,
        UpgradeItemType.FIRMWARE,
        UpgradeItemType.SAFE,
        UpgradeItemType.STUDIO,
    )
    assert canonical_order(requested) == (
        UpgradeItemType.FIRMWARE,
        UpgradeItemType.STUDIO,
        UpgradeItemType.SAFE,
        UpgradeItemType.PWR,
    )


def test_duplicate_item_is_configuration_error() -> None:
    with pytest.raises(ConfigurationError):
        canonical_order((UpgradeItemType.SERVO, UpgradeItemType.SERVO))


def test_unknown_item_is_configuration_error() -> None:
    unknown = cast(UpgradeItemType, "bogus")
    with pytest.raises(ConfigurationError):
        canonical_order((unknown,))


def test_registry_returns_fixed_order() -> None:
    upgraders = create_upgraders()
    assert tuple(upgrader.item for upgrader in upgraders) == UPGRADE_ORDER


def test_placeholder_modules_do_not_write() -> None:
    for upgrader in create_upgraders():
        with pytest.raises(UpgradeNotImplementedError):
            upgrader.read_current_version(cast(DeviceSession, None))
