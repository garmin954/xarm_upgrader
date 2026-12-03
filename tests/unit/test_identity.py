"""Identity validation tests."""

from __future__ import annotations

import pytest

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.exceptions import DeviceIdentityError
from xarm_upgrader.domain.models.device import DeviceInfo
from xarm_upgrader.domain.policies.identity import (
    controller_model_from_sn,
    validate_arm_sn,
    validate_controller_sn,
    validate_device_identity,
)


def _device(**overrides: object) -> DeviceInfo:
    values: dict[str, object] = {
        "ip": "192.168.1.101",
        "arm_sn": "XS130512345678",
        "arm_model": ArmModel.XS1305,
        "controller_sn": "DG1000ABC123",
        "controller_model": ControllerModel.DG1000,
        "architecture": Architecture.AARCH64,
        "axis_count": 7,
        "device_type": 1,
    }
    values.update(overrides)
    return DeviceInfo(**values)  # type: ignore[arg-type]


def test_valid_arm_sn() -> None:
    assert validate_arm_sn("XS130512345678") == "XS130512345678"


@pytest.mark.parametrize("sn", ["", "SHORT", "XS13051234567", "XS1305123456789", "XS-30512345678"])
def test_invalid_arm_sn(sn: str) -> None:
    with pytest.raises(DeviceIdentityError):
        validate_arm_sn(sn)


def test_controller_sn_rules() -> None:
    assert validate_controller_sn("DG1000ABC123") == "DG1000ABC123"
    assert controller_model_from_sn("DL1000XYZ") is ControllerModel.DG1000
    assert controller_model_from_sn("DG1000XYZ") is ControllerModel.DG1000
    for sn in ("", "XX0000", "DG2000XYZ", "AB1000XYZ"):
        with pytest.raises(DeviceIdentityError):
            controller_model_from_sn(sn)


def test_supported_device_passes() -> None:
    device = _device()
    assert validate_device_identity(device) is device


def test_device_rejects_bad_identity() -> None:
    with pytest.raises(DeviceIdentityError):
        validate_device_identity(_device(arm_sn="bad"))
    with pytest.raises(DeviceIdentityError):
        validate_device_identity(_device(controller_sn=""))
