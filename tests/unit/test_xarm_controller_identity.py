"""xArm 控制器（Lite6/DG1000）身份读取与校验的单元测试。"""

from __future__ import annotations

from typing import Any

import pytest

from xarm_upgrader.devices.sdk.adapter import XArmSdkAdapter
from xarm_upgrader.devices.xarm_controller.identity import read_controller_identity
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.exceptions import DeviceIdentityError


class FakeArm:
    """模拟 ``api.arm``；电源板方法只在这里定义。"""

    def get_power_board_version(self) -> Any:
        return (0, [5, 6, 11, 5, 6, 15])


class FakeSdk:
    """按 SDK 1.18.11 结构构造的假 SDK。

    与真实 SDK 一致：``sn`` / ``control_box_sn`` 属性在
    ``get_robot_sn()`` 调用前只有机型，调用后才变成完整序列号。
    """

    def __init__(self, **overrides: Any) -> None:
        self._values: dict[str, Any] = {
            "version_number": (2, 7, 110),
            "sn": "XI130512345678",
            "control_box_sn": "DG100022050L01",
            "axis": 6,
            "device_type": 7,
            "tgpio": (0, "3.1.7"),
        }
        self._values.update(overrides)
        self._model_hint = "XI1305"
        self._control_model_hint = "DG1000"

    @property
    def version_number(self) -> Any:
        return self._values["version_number"]

    @property
    def sn(self) -> Any:
        return self._values["sn"]

    @property
    def control_box_sn(self) -> Any:
        return self._values["control_box_sn"]

    @property
    def axis(self) -> Any:
        return self._values["axis"]

    @property
    def device_type(self) -> Any:
        return self._values["device_type"]

    @property
    def arm(self) -> FakeArm:
        return FakeArm()

    def get_servo_version(self, servo_id: int) -> Any:
        return (0, "5.0.19")

    def get_tgpio_version(self) -> Any:
        return self._values["tgpio"]

    def get_robot_sn(self) -> Any:
        """返回完整 SN；属性已是完整值，直接返回成功码。"""
        return (0, self._values["sn"])


def _read(**overrides: Any) -> Any:
    return read_controller_identity(
        XArmSdkAdapter(FakeSdk(**overrides)),
        ip="192.168.1.76",
        architecture=Architecture.AARCH64,
    )


def test_reads_xi1305_identity() -> None:
    """XI1305 实机形状：6 轴、DG1000、aarch64。"""
    device = _read()

    assert device.ip == "192.168.1.76"
    assert device.arm_sn == "XI130512345678"
    assert device.arm_model is ArmModel.XI1305
    assert device.controller_sn == "DG100022050L01"
    assert device.controller_model is ControllerModel.DG1000
    assert device.architecture is Architecture.AARCH64
    assert device.axis_count == 6
    assert device.device_type == 7


@pytest.mark.parametrize(
    ("sn", "axis"),
    [("XF130512345678", 5), ("XI130512345678", 6), ("XS130512345678", 7)],
)
def test_accepts_all_supported_models(sn: str, axis: int) -> None:
    device = _read(sn=sn, axis=axis)
    assert device.axis_count == axis


def test_uses_sdk_axis_without_sn_cross_check() -> None:
    """轴数直接采用 SDK 值，不按 SN 交叉校验。"""
    device = _read(axis=7)
    assert device.axis_count == 7


def test_rejects_non_lite6_controller() -> None:
    with pytest.raises(DeviceIdentityError):
        _read(control_box_sn="AC130022050L01")


def test_rejects_placeholder_controller_sn() -> None:
    with pytest.raises(DeviceIdentityError):
        _read(control_box_sn="XX0000")


def test_rejects_short_controller_sn() -> None:
    with pytest.raises(DeviceIdentityError):
        _read(control_box_sn="DG1000ABC123")


def test_rejects_dl_prefix_controller_sn() -> None:
    with pytest.raises(DeviceIdentityError):
        _read(control_box_sn="DL100022050L01")


def test_rejects_unsupported_generation() -> None:
    with pytest.raises(DeviceIdentityError):
        _read(sn="XS130412345678", axis=7)
