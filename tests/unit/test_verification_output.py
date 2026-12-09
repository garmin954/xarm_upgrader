"""``Co0VerificationOutput`` 的离线测试。

全部使用假 SDK 与虚拟时钟：不连接设备、不写 CO0、不使能、不运动。
"""

from __future__ import annotations

from typing import Any

import pytest

from xarm_upgrader.devices.xarm_controller.verification_output import Co0VerificationOutput
from xarm_upgrader.domain.exceptions import DeviceReadError, VerificationError


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeReport:
    def __init__(self) -> None:
        self.cgpio_digital_output_configuration_io_status = 0
        self.cgpio_digital_output_io_config = [0] * 16
        self.cgpio_module_status = 0
        self.cgpio_module_error_code = 0


class FakeArm:
    def __init__(self, report: FakeReport) -> None:
        self.report_data = report


class FakeSdk:
    def __init__(
        self,
        *,
        function: int = 0,
        module_state: int = 0,
        module_error: int = 0,
        apply_high: bool = True,
        apply_restore: bool = True,
        return_code: int = 1,
    ) -> None:
        self.report = FakeReport()
        self.report.cgpio_digital_output_io_config[0] = function
        self.report.cgpio_module_status = module_state
        self.report.cgpio_module_error_code = module_error
        self.arm = FakeArm(self.report)
        self.apply_high = apply_high
        self.apply_restore = apply_restore
        self.return_code = return_code
        self.calls: list[tuple[int, int, bool]] = []

    def set_cgpio_digital(self, ionum: int, value: int, sync: bool = True) -> int:
        self.calls.append((ionum, value, sync))
        if value == 1 and self.apply_high:
            self.report.cgpio_digital_output_configuration_io_status = 1
        if value == 0 and self.apply_restore:
            self.report.cgpio_digital_output_configuration_io_status = 0
        return self.return_code


class FallbackSdk:
    """没有 rich 上报，走 ``get_cgpio_state()`` 的 SDK。"""

    def __init__(self) -> None:
        self.value = 0
        self.function = 0
        self.calls: list[tuple[int, int, bool]] = []

    def get_cgpio_state(self) -> tuple[int, list[Any]]:
        states: list[Any] = [
            0,
            0,
            0,
            0,
            0,
            self.value,
            0,
            0,
            0,
            0,
            [0] * 8,
            [self.function] + [0] * 7,
        ]
        return 0, states

    def set_cgpio_digital(self, ionum: int, value: int, sync: bool = True) -> int:
        self.calls.append((ionum, value, sync))
        self.value = value
        return 1


def _control(sdk: Any, clock: FakeClock) -> Co0VerificationOutput:
    return Co0VerificationOutput(
        sdk,
        clock=clock,
        sleep=clock.sleep,
        readback_timeout_s=0.01,
        poll_s=0.01,
    )


def test_set_high_and_restore_uses_readback_not_return_code() -> None:
    clock = FakeClock()
    sdk = FakeSdk(return_code=1)
    control = _control(sdk, clock)

    control.set_high()
    assert sdk.report.cgpio_digital_output_configuration_io_status == 1
    control.restore()

    assert sdk.report.cgpio_digital_output_configuration_io_status == 0
    assert sdk.calls == [(0, 1, False), (0, 0, False)]


def test_reopen_toggles_low_then_high_and_restore_still_wins() -> None:
    clock = FakeClock()
    sdk = FakeSdk(return_code=1)
    control = _control(sdk, clock)

    control.set_high()
    control.reopen()
    assert sdk.report.cgpio_digital_output_configuration_io_status == 1
    control.restore()

    assert sdk.calls == [(0, 1, False), (0, 0, False), (0, 1, False), (0, 0, False)]
    assert sdk.report.cgpio_digital_output_configuration_io_status == 0


def test_reopen_requires_set_high_first() -> None:
    clock = FakeClock()
    sdk = FakeSdk()

    with pytest.raises(VerificationError, match="must be set high"):
        _control(sdk, clock).reopen()

    assert sdk.calls == []


def test_set_high_rejects_non_general_output() -> None:
    clock = FakeClock()
    sdk = FakeSdk(function=1)

    with pytest.raises(DeviceReadError, match="not configured as a general output"):
        _control(sdk, clock).set_high()

    assert sdk.calls == []


def test_set_high_rejects_abnormal_gpio_module() -> None:
    clock = FakeClock()
    sdk = FakeSdk(module_state=1)

    with pytest.raises(DeviceReadError, match="GPIO module is not normal"):
        _control(sdk, clock).set_high()

    assert sdk.calls == []


def test_high_readback_timeout_still_allows_restore() -> None:
    clock = FakeClock()
    sdk = FakeSdk(apply_high=False)
    control = _control(sdk, clock)

    with pytest.raises(DeviceReadError, match="did not read back high"):
        control.set_high()

    # 写高失败后仍必须能恢复：restore 会写回原值 0。
    control.restore()
    assert sdk.calls == [(0, 1, False), (0, 0, False)]


def test_restore_readback_timeout_raises() -> None:
    clock = FakeClock()
    sdk = FakeSdk(apply_restore=False)
    control = _control(sdk, clock)
    control.set_high()

    with pytest.raises(VerificationError, match="could not be restored"):
        control.restore()

    assert sdk.report.cgpio_digital_output_configuration_io_status == 1


def test_fallback_to_get_cgpio_state() -> None:
    clock = FakeClock()
    sdk = FallbackSdk()
    control = _control(sdk, clock)

    control.set_high()
    assert sdk.value == 1
    control.restore()
    assert sdk.value == 0
    assert sdk.calls == [(0, 1, False), (0, 0, False)]
