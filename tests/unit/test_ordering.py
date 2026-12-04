"""Module ordering and registry tests."""

from __future__ import annotations

from typing import Any, cast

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


def test_unported_modules_refuse_to_install() -> None:
    """未接线的模块必须抛 ``UpgradeNotImplementedError``，不能"看起来能跑"。

    这是"不得猜测实现"的可执行版本：占位模块不会尝试任何设备操作。
    """
    implemented = {UpgradeItemType.FIRMWARE, UpgradeItemType.STUDIO}
    for upgrader in create_upgraders():
        if upgrader.item in implemented:
            continue  # 已接线，见 test_firmware_upgrader.py 与 test_studio_installer.py
        with pytest.raises(UpgradeNotImplementedError):
            upgrader.install(
                cast(DeviceSession, None),
                cast(Any, None),
                cast(Any, None),
            )


def test_firmware_upgrader_is_wired() -> None:
    by_item = {upgrader.item: upgrader for upgrader in create_upgraders()}
    assert type(by_item[UpgradeItemType.FIRMWARE]).__name__ == "FirmwareUpgrader"
