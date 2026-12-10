"""``scripts/recover_with_assumed_versions.py`` 的临时版本代理测试。

只验证代理不会调用真实的 ``get_servo_version`` / ``get_tgpio_version``，
以及 Servo 断使能假设只在控制器 state=4 时生效；不连接真机。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import DeviceReadError
from xarm_upgrader.domain.models.device import DeviceInfo
from xarm_upgrader.domain.models.version import Version

IP = "192.168.1.76"
_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "recover_with_assumed_versions.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("recover_with_assumed_versions", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["recover_with_assumed_versions"] = module
    spec.loader.exec_module(module)
    return module


def _device() -> DeviceInfo:
    return DeviceInfo(
        ip=IP,
        arm_sn="XF130505D43A02",
        arm_model=ArmModel.XF1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=Architecture.AARCH64,
        axis_count=5,
        device_type=5,
    )


class _FakeSdk:
    def __init__(self, state: int) -> None:
        self.state = state


class FakeInnerSession:
    """只实现代理需要的字段；读取版本/使能状态会直接失败。"""

    def __init__(self, *, state: int = 4) -> None:
        self.ip = IP
        self._sdk = _FakeSdk(state)
        self.identity_calls = 0
        self.motor_calls = 0
        self.closed = False

    def read_identity(self) -> DeviceInfo:
        self.identity_calls += 1
        return _device()

    def read_versions(self) -> Any:
        raise AssertionError("the proxy must not call read_versions on the SDK session")

    def read_strict_versions(self) -> Any:
        raise AssertionError("the proxy must not call read_strict_versions on the SDK session")

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        self.motor_calls += 1
        raise DeviceReadError("motor enable states are unavailable", stage="sdk")

    def close(self) -> None:
        self.closed = True


def test_servo_versions_are_assumed_without_calling_the_sdk() -> None:
    script = _load_script()
    inner = FakeInnerSession()
    session = script.AssumedVersionSession(
        inner,
        module=UpgradeItemType.SERVO,
        current_version=Version.parse("5.0.18"),
        assume_motors_disabled=True,
    )

    versions = session.read_versions()

    assert [axis.axis for axis in versions.servo] == [1, 2, 3, 4, 5]
    assert all(axis.version.normalized == "5.0.18" for axis in versions.servo)
    assert inner.identity_calls == 1


def test_end_io_version_is_assumed_without_calling_the_sdk() -> None:
    script = _load_script()
    inner = FakeInnerSession()
    session = script.AssumedVersionSession(
        inner,
        module=UpgradeItemType.END_IO,
        current_version=Version.parse("3.1.6"),
        assume_motors_disabled=False,
    )

    versions = session.read_versions()

    assert versions.end_io is not None
    assert versions.end_io.normalized == "3.1.6"
    assert versions.servo == ()


def test_motor_states_are_assumed_disabled_only_in_state_4() -> None:
    script = _load_script()
    inner = FakeInnerSession(state=4)
    session = script.AssumedVersionSession(
        inner,
        module=UpgradeItemType.SERVO,
        current_version=Version.parse("5.0.18"),
        assume_motors_disabled=True,
    )

    assert session.read_motor_enable_states() == (False,) * 5
    assert inner.motor_calls == 0


def test_motor_gate_is_not_bypassed_outside_state_4() -> None:
    script = _load_script()
    inner = FakeInnerSession(state=5)
    session = script.AssumedVersionSession(
        inner,
        module=UpgradeItemType.SERVO,
        current_version=Version.parse("5.0.18"),
        assume_motors_disabled=True,
    )

    try:
        session.read_motor_enable_states()
    except DeviceReadError:
        pass
    else:
        raise AssertionError("state != 4 must not bypass the motor gate")
    assert inner.motor_calls == 1


def test_other_session_attributes_are_delegated() -> None:
    script = _load_script()
    inner = FakeInnerSession()
    session = script.AssumedVersionSession(
        inner,
        module=UpgradeItemType.END_IO,
        current_version=Version.parse("3.1.6"),
        assume_motors_disabled=False,
    )

    assert session.ip == IP
    session.close()
    assert inner.closed is True
