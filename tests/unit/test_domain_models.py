"""Domain model invariants that must not be weakened."""

from __future__ import annotations

from pathlib import Path

import pytest

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import ConfigurationError
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.upgrade import UpgradeContext
from xarm_upgrader.domain.models.version import Version


class _NeverCancelled:
    @property
    def is_cancelled(self) -> bool:
        return False

    def raise_if_cancelled(self, stage: str) -> None:
        del stage


def _device() -> DeviceInfo:
    return DeviceInfo(
        ip="192.168.1.101",
        arm_sn="XS130512345678",
        arm_model=ArmModel.XS1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=Architecture.AARCH64,
        axis_count=7,
    )


def _context(tmp_path: Path, *, driver_retry: int) -> UpgradeContext:
    return UpgradeContext(
        device=_device(),
        versions=DeviceVersions(),
        target_version=Version.parse("2.8.2"),
        package_root=tmp_path / "packages",
        flash_tool_dir=tmp_path / "tools",
        command_timeout_s=60,
        transfer_timeout_s=60,
        driver_retry=driver_retry,
        cancellation=_NeverCancelled(),
    )


def test_driver_retry_accepts_non_negative_retry_count(tmp_path: Path) -> None:
    assert _context(tmp_path, driver_retry=0).driver_retry == 0
    assert _context(tmp_path, driver_retry=2).driver_retry == 2
    with pytest.raises(ConfigurationError):
        _context(tmp_path, driver_retry=-1)


def test_single_item_version_lookup() -> None:
    versions = DeviceVersions(firmware=Version.parse("2.8.2"))
    assert versions.single_item_version(UpgradeItemType.FIRMWARE) == Version.parse("2.8.2")
    with pytest.raises(ValueError):
        versions.single_item_version(UpgradeItemType.SERVO)


def test_servo_versions_are_multi_axis() -> None:
    versions = DeviceVersions(
        servo=(
            AxisVersion(axis=1, version=Version.parse("5.0.19")),
            AxisVersion(axis=2, version=Version.parse("5.0.19")),
        )
    )
    assert [axis.axis for axis in versions.servo] == [1, 2]
