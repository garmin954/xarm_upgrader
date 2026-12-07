"""身份校验规则测试。"""

from __future__ import annotations

import pytest

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.exceptions import DeviceIdentityError
from xarm_upgrader.domain.models.device import DeviceInfo
from xarm_upgrader.domain.policies.identity import (
    arm_model_from_sn,
    axis_count_from_sn,
    controller_model_from_sn,
    cross_check_axis_count,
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


@pytest.mark.parametrize(
    ("sn", "model", "axis"),
    [
        ("XF130512345678", ArmModel.XF1305, 5),
        ("XI130512345678", ArmModel.XI1305, 6),
        ("XS130512345678", ArmModel.XS1305, 7),
    ],
)
def test_arm_model_and_axis_from_sn(sn: str, model: ArmModel, axis: int) -> None:
    """F=5、I=6、S=7，与 SDK axis_map 一致。"""
    assert arm_model_from_sn(sn) is model
    assert axis_count_from_sn(sn) == axis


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


def test_cross_check_axis_count() -> None:
    """SDK 轴数与 SN 映射必须一致。"""
    assert cross_check_axis_count("XI130512345678", 6) == 6
    with pytest.raises(DeviceIdentityError):
        cross_check_axis_count("XI130512345678", 7)


def test_controller_sn_rules() -> None:
    assert validate_controller_sn("DG1000ABC123") == "DG1000ABC123"
    assert controller_model_from_sn("DL1000XYZ") is ControllerModel.DG1000
    assert controller_model_from_sn("DG1000XYZ") is ControllerModel.DG1000
    for sn in ("", "XX0000", "DG2000XYZ", "AB1000XYZ"):
        with pytest.raises(DeviceIdentityError):
            controller_model_from_sn(sn)


@pytest.mark.parametrize(
    ("sn", "expected"),
    [
        ("DG1000ABC123", True),
        ("DL1000XYZ", True),
        ("DG2000ABC", False),
        ("AC1000ABC", False),
        ("", False),
        ("DG", False),
        # 旧工具规则只看前 5 位；真实 SN 更长，长度校验在别处
        ("DG100", True),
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


def test_device_rejects_axis_mismatch() -> None:
    """SN 为 XI（6 轴）但 SDK 报 7 轴时必须阻断。"""
    with pytest.raises(DeviceIdentityError):
        validate_device_identity(
            _device(arm_sn="XI130512345678", arm_model=ArmModel.XI1305, axis_count=7)
        )


def test_device_rejects_non_dg1000_controller_sn() -> None:
    with pytest.raises(DeviceIdentityError):
        validate_device_identity(_device(controller_sn="AC1000ABC"))


def test_upgrade_gate_accepts_only_xs1305_with_dg1000() -> None:
    """升级门禁放行客户确认的目标组合。"""
    device = _device()
    assert ensure_upgrade_supported(device) is device


@pytest.mark.parametrize(
    ("arm_sn", "arm_model", "axis"),
    [
        ("XF130512345678", ArmModel.XF1305, 5),
        ("XI130512345678", ArmModel.XI1305, 6),
    ],
)
def test_upgrade_gate_rejects_other_1305_arm_models(
    arm_sn: str,
    arm_model: ArmModel,
    axis: int,
) -> None:
    """同属 1305 代际的 XF/XI 可被识别，但不得进入升级。"""
    device = _device(arm_sn=arm_sn, arm_model=arm_model, axis_count=axis)
    assert validate_device_identity(device) is device
    with pytest.raises(DeviceIdentityError, match=r"only XS1305 \+ DG1000"):
        ensure_upgrade_supported(device)


def test_upgrade_gate_accepts_explicitly_allowed_extra_model() -> None:
    """``allow_arm_models`` 是显式临时例外，只放宽机型这一项。"""
    device = _device(
        arm_sn="XI130512345678",
        arm_model=ArmModel.XI1305,
        axis_count=6,
    )

    assert (
        ensure_upgrade_supported(
            device,
            allowed_arm_models=frozenset({ArmModel.XI1305}),
        )
        is device
    )


def test_upgrade_gate_extra_model_does_not_allow_other_models() -> None:
    device = _device(
        arm_sn="XF130512345678",
        arm_model=ArmModel.XF1305,
        axis_count=5,
    )

    with pytest.raises(DeviceIdentityError, match="allowed by this configuration"):
        ensure_upgrade_supported(
            device,
            allowed_arm_models=frozenset({ArmModel.XI1305}),
        )
