"""身份校验规则测试。"""

from __future__ import annotations

import pytest

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.exceptions import DeviceIdentityError
from xarm_upgrader.domain.models.device import DeviceInfo
from xarm_upgrader.domain.policies.identity import (
    arm_model_from_sn,
    controller_model_from_sn,
    ensure_upgrade_supported,
    is_lite6_controller,
    validate_arm_sn,
    validate_controller_sn,
    validate_device_identity,
)


def _device(**overrides: object) -> DeviceInfo:
    values: dict[str, object] = {
        "ip": "192.168.1.101",
        "arm_sn": "XS130512345678",
        "arm_model": ArmModel.XS1305,
        "controller_sn": "DG100022050L01",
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


@pytest.mark.parametrize(
    ("sn", "model"),
    [
        ("XF130512345678", ArmModel.XF1305),
        ("XI130512345678", ArmModel.XI1305),
        ("XS130512345678", ArmModel.XS1305),
    ],
)
def test_arm_model_from_sn(sn: str, model: ArmModel) -> None:
    """SN 只解析机型，不推导轴数。"""
    assert arm_model_from_sn(sn) is model


def test_arm_sn_second_char_x_is_rejected() -> None:
    """旧工具的 ``sn[1] == 'X' -> 6`` 分支 SDK 不支持，必须拒绝。"""
    with pytest.raises(DeviceIdentityError):
        arm_model_from_sn("XX130512345678")


def test_arm_sn_must_start_with_x() -> None:
    with pytest.raises(DeviceIdentityError):
        arm_model_from_sn("AS130512345678")


def test_non_1305_generation_is_rejected() -> None:
    """初版只支持 1305 代际，其它代际不得默认兼容。"""
    with pytest.raises(DeviceIdentityError):
        arm_model_from_sn("XS130412345678")


def test_validate_device_identity_keeps_sdk_axis_without_sn_cross_check() -> None:
    """轴数以 SDK 为准，不按 SN 再做交叉拒绝。"""
    device = _device(
        arm_sn="XI130512345678",
        arm_model=ArmModel.XI1305,
        axis_count=7,
    )
    assert validate_device_identity(device) is device
    assert device.axis_count == 7


def test_controller_sn_rules() -> None:
    assert validate_controller_sn("DG100022050L01") == "DG100022050L01"
    assert controller_model_from_sn("DG100022050L01") is ControllerModel.DG1000
    for sn in (
        "",
        "XX0000",
        "DG1000",
        "DG1000ABC123",
        "DG100022050L0",
        "DG100022050L011",
        "DG100022050L0-",
        "DG200022050L01",
        "DL100022050L01",
        "AB100022050L01",
        "dg100022050L01",
    ):
        with pytest.raises(DeviceIdentityError):
            controller_model_from_sn(sn)
        with pytest.raises(DeviceIdentityError):
            validate_controller_sn(sn)


@pytest.mark.parametrize(
    ("sn", "expected"),
    [
        ("DG100022050L01", True),
        ("DG1000ABCD1234", True),
        ("DG1000ABC123", False),
        ("DG100022050L0", False),
        ("DG100022050L011", False),
        ("DG100022050L0-", False),
        ("DG200022050L01", False),
        ("AC100022050L01", False),
        ("DL100022050L01", False),
        ("dg100022050L01", False),
        ("", False),
        ("DG", False),
    ],
)
def test_is_lite6_controller(sn: str, expected: bool) -> None:
    assert is_lite6_controller(sn) is expected


def test_supported_device_passes() -> None:
    device = _device()
    assert validate_device_identity(device) is device


def test_device_rejects_bad_identity() -> None:
    with pytest.raises(DeviceIdentityError):
        validate_device_identity(_device(arm_sn="bad"))
    with pytest.raises(DeviceIdentityError):
        validate_device_identity(_device(controller_sn=""))


def test_device_rejects_non_dg1000_controller_sn() -> None:
    with pytest.raises(DeviceIdentityError):
        validate_device_identity(_device(controller_sn="AC1000ABC"))


@pytest.mark.parametrize(
    ("arm_sn", "arm_model", "axis"),
    [
        ("XF130512345678", ArmModel.XF1305, 5),
        ("XI130512345678", ArmModel.XI1305, 6),
        ("XS130512345678", ArmModel.XS1305, 7),
    ],
)
def test_upgrade_gate_accepts_all_official_1305_models(
    arm_sn: str,
    arm_model: ArmModel,
    axis: int,
) -> None:
    """2026-12-10 起 XF/XI/XS 1305 + DG1000 均为正式支持组合。"""
    device = _device(arm_sn=arm_sn, arm_model=arm_model, axis_count=axis)
    assert validate_device_identity(device) is device
    assert ensure_upgrade_supported(device) is device


def test_allow_arm_models_does_not_change_official_support() -> None:
    """``allow_arm_models`` 保留给未来机型，不再影响 XF/XI/XS。"""
    device = _device(
        arm_sn="XI130512345678",
        arm_model=ArmModel.XI1305,
        axis_count=6,
    )

    assert ensure_upgrade_supported(device) is device
    assert (
        ensure_upgrade_supported(
            device,
            allowed_arm_models=frozenset({ArmModel.XF1305}),
        )
        is device
    )
