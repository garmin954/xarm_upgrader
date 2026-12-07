"""``scripts/hardware_co0_enable_probe.py`` 的离线测试。

全部使用假会话与假 SDK：不连接设备、不写 CO0、不使能、不运动。
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from xarm_upgrader.domain.enums.device import (
    Architecture,
    ArmModel,
    ControllerModel,
)
from xarm_upgrader.domain.models.device import DeviceInfo

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_co0_enable_probe.py"
IP = "192.168.1.76"


def _load_script() -> types.ModuleType:
    """按文件路径加载诊断脚本，避免 scripts 变成包。"""
    spec = importlib.util.spec_from_file_location("h_co0_probe", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["h_co0_probe"] = module
    spec.loader.exec_module(module)
    return module


h = _load_script()


class FakeClock:
    """虚拟时钟；``sleep`` 推进时间，避免测试真正等待。"""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _config() -> Any:
    return SimpleNamespace(
        common=SimpleNamespace(connect_timeout_s=10.0),
    )


def _identity(architecture: Architecture = Architecture.AARCH64) -> DeviceInfo:
    return DeviceInfo(
        ip=IP,
        arm_sn="XS130510D43A04",
        arm_model=ArmModel.XS1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=architecture,
        axis_count=7,
        device_type=7,
    )


class FakeSession:
    def __init__(self, architecture: Architecture = Architecture.AARCH64) -> None:
        self.architecture = architecture
        self.connected = False
        self.closed = False

    def connect(self, timeout_s: float) -> None:
        del timeout_s
        self.connected = True

    def read_architecture(self) -> Architecture:
        return self.architecture

    def read_identity(self) -> DeviceInfo:
        return _identity(self.architecture)

    def close(self) -> None:
        self.closed = True


class FakeFactory:
    def __init__(self, session: FakeSession | None = None) -> None:
        self.session = session or FakeSession()
        self.calls = 0

    def open(self, ip: str, *, config: Any) -> FakeSession:
        del ip, config
        self.calls += 1
        return self.session


class FakeReportData:
    """模拟 rich 上报中的 CGPIO 字段。"""

    cgpio_digital_output_function_io_status = 1
    cgpio_digital_output_configuration_io_status = 1
    cgpio_digital_output_io_config = [0] * 8
    cgpio_module_status = 0
    cgpio_module_error_code = 0


class FakeArm:
    report_data = FakeReportData()


class FakeApi:
    """模拟 SDK 的 CO0 / 使能 / 版本读取表面。"""

    def __init__(
        self,
        *,
        motors_enabled: bool = False,
        motor_state_raw: list[int] | None = None,
        co0_configuring: int = 0,
        co0_function: int = 0,
        versions_readable_after_enable: bool = True,
        co0_high_makes_versions_readable: bool = False,
        fail_cgpio_write: bool = False,
        fail_cgpio_read: bool = False,
        fail_motion_enable: bool = False,
        fail_motion_disable: bool = False,
        fail_mode: bool = False,
        fail_state: bool = False,
        cgpio_return_code: int = 0,
        motion_return_code: int = 0,
        mode_return_code: int = 0,
        state_return_code: int = 0,
        error_code: int = 0,
    ) -> None:
        self.axis = 7
        self.device_type = 7
        self.connected = True
        self.state = 0
        self.mode = 0
        self.error_code = error_code
        self.warn_code = 0
        self.version_number = (2, 8, 2)
        self.sn = "XS130510D43A04"
        self.control_box_sn = "DG100022050L01"
        self.co0_configuring = co0_configuring
        self.co0_functional = co0_configuring
        self.co0_function = co0_function
        self.motors_enabled = motors_enabled
        self.motor_state_raw = motor_state_raw
        self.versions_readable_after_enable = versions_readable_after_enable
        self.co0_high_makes_versions_readable = co0_high_makes_versions_readable
        self.fail_cgpio_write = fail_cgpio_write
        self.fail_cgpio_read = fail_cgpio_read
        self.fail_motion_enable = fail_motion_enable
        self.fail_motion_disable = fail_motion_disable
        self.fail_mode = fail_mode
        self.fail_state = fail_state
        self.cgpio_return_code = cgpio_return_code
        self.motion_return_code = motion_return_code
        self.mode_return_code = mode_return_code
        self.state_return_code = state_return_code
        self.calls: list[tuple[str, ...]] = []
        self.disconnect_calls = 0

    @property
    def motor_enable_states(self) -> list[int]:
        if self.motor_state_raw is not None:
            return list(self.motor_state_raw)
        value = 1 if self.motors_enabled else 0
        return [value] * self.axis

    @property
    def versions_readable(self) -> bool:
        if not self.versions_readable_after_enable:
            return False
        if self.motors_enabled:
            return True
        return self.co0_high_makes_versions_readable and self.co0_configuring == 1

    def get_cgpio_state(self) -> tuple[int, list[Any]]:
        if self.fail_cgpio_read:
            raise RuntimeError("injected: cannot read cgpio state")
        states: list[Any] = [
            0,
            0,
            0,
            0,
            self.co0_functional,
            self.co0_configuring,
            0,
            0,
            0,
            0,
            [0] * 8,
            [self.co0_function] + [0] * 7,
        ]
        return 0, states

    def set_cgpio_digital(
        self,
        ionum: int,
        value: int,
        delay_sec: int | None = None,
        sync: bool = True,
    ) -> int:
        del delay_sec, sync
        self.calls.append(("set_cgpio_digital", str(ionum), str(value)))
        if self.fail_cgpio_write:
            return -1
        self.co0_configuring = value
        self.co0_functional = value
        return self.cgpio_return_code

    def motion_enable(self, enable: bool, servo_id: int | None = None) -> int:
        del servo_id
        self.calls.append(("motion_enable", str(enable)))
        if enable and self.fail_motion_enable:
            return -1
        if not enable and self.fail_motion_disable:
            return -1
        self.motors_enabled = enable
        return self.motion_return_code

    def set_mode(self, mode: int) -> int:
        self.calls.append(("set_mode", str(mode)))
        if self.fail_mode:
            return -1
        self.mode = mode
        return self.mode_return_code

    def set_state(self, state: int) -> int:
        self.calls.append(("set_state", str(state)))
        if self.fail_state:
            return -1
        self.state = state
        return self.state_return_code

    def get_servo_version(self, axis: int) -> tuple[int, str | None]:
        if self.versions_readable:
            return 0, "5.0.19"
        return 10, None

    def get_tgpio_version(self) -> tuple[int, str]:
        if self.versions_readable:
            return 0, "3.1.7"
        return 0, "*.*.*"

    def get_power_board_version(self) -> tuple[int, list[int]]:
        if self.versions_readable:
            return 0, [5, 6, 11, 5, 6, 15]
        return 0, [0, 0, 0, 0, 0, 0]

    def disconnect(self) -> None:
        self.disconnect_calls += 1


def _run(
    api: FakeApi,
    *,
    factory: FakeFactory | None = None,
    clock: FakeClock | None = None,
    version_timeout_s: float = 1.0,
    preview_only: bool = False,
    co0_only: bool = False,
) -> dict[str, Any]:
    clock = clock or FakeClock()
    return h.probe(
        IP,
        _config(),
        session_factory=factory or FakeFactory(),
        api=api,
        studio_reader=None,
        clock=clock,
        sleep=clock.sleep,
        enable_timeout_s=1.0,
        version_timeout_s=version_timeout_s,
        preview_only=preview_only,
        co0_only=co0_only,
    )


def test_main_requires_both_authorization_flags() -> None:
    """缺少授权或安全确认时不得连接设备。"""
    assert h.main(["--ip", IP]) == 2
    assert h.main(["--ip", IP, "--allow-enable-probe"]) == 2


def test_happy_path_enables_reads_versions_and_restores() -> None:
    api = FakeApi()

    report = _run(api)

    assert report["checks"]["succeeded"] is True
    assert report["already_enabled"] is False
    assert report["before"]["versions"]["servo"]["ok"] is False
    assert report["after_enable"]["versions"]["servo"]["ok"] is True
    assert report["after_enable"]["versions"]["servo"]["value"] == {
        "1": "5.0.19",
        "2": "5.0.19",
        "3": "5.0.19",
        "4": "5.0.19",
        "5": "5.0.19",
        "6": "5.0.19",
        "7": "5.0.19",
    }
    assert report["after_enable"]["versions"]["end_io"]["value"] == "3.1.7"
    assert report["restore"]["ok"] is True
    assert report["restore"]["motor_disabled"] is True
    assert report["restore"]["co0_restored"] is True
    assert api.calls == [
        ("set_cgpio_digital", "0", "1"),
        ("motion_enable", "True"),
        ("set_mode", "0"),
        ("set_state", "0"),
        ("motion_enable", "False"),
        ("set_cgpio_digital", "0", "0"),
    ]


def test_read_cgpio_state_prefers_rich_report() -> None:
    api = FakeApi(fail_cgpio_read=True)
    api.arm = FakeArm()

    state = h.read_cgpio_state(api)

    assert state["source"] == "report"
    assert state["co0_configuring"] == 1
    assert state["co0_function"] == 0
    assert state["module_state"] == 0


def test_read_cgpio_state_falls_back_to_command() -> None:
    api = FakeApi()

    state = h.read_cgpio_state(api)

    assert state["source"] == "get_cgpio_state"
    assert state["co0_configuring"] == 0


def test_co0_only_reads_versions_without_enabling() -> None:
    """仅 CO0 置高即可让版本可读时，不应调用 motion_enable。"""
    api = FakeApi(co0_high_makes_versions_readable=True)

    report = _run(api, co0_only=True)

    assert report["co0_only"] is True
    assert report["checks"]["succeeded"] is True
    assert report["checks"]["arm_enabled"] is True
    assert ("motion_enable", "True") not in api.calls
    assert report["restore"]["ok"] is True
    assert report["restore"]["co0_restored"] is True


def test_co0_only_allows_controller_error_when_versions_readable() -> None:
    """CO0-only 不使能，允许在 error_code=2 时继续读版本，但记录错误码。"""
    api = FakeApi(error_code=2, co0_high_makes_versions_readable=True)

    report = _run(api, co0_only=True)

    assert report["checks"]["controller_error_free"] is False
    assert report["checks"]["succeeded"] is True
    assert ("motion_enable", "True") not in api.calls
    assert report["restore"]["ok"] is True


def test_co0_only_times_out_when_versions_stay_unreadable() -> None:
    api = FakeApi()

    report = _run(api, co0_only=True)

    assert report["co0_only"] is True
    assert report["checks"]["succeeded"] is False
    assert report["checks"]["servo_versions_readable"] is False
    assert ("motion_enable", "True") not in api.calls
    assert report["restore"]["ok"] is True


def test_sdk_code_one_but_readback_succeeds() -> None:
    """真机实测：写 CO0/使能可能返回 code 1，但实际已生效；以回读为准。"""
    api = FakeApi(
        cgpio_return_code=1,
        motion_return_code=1,
        mode_return_code=1,
        state_return_code=1,
    )

    report = _run(api)

    assert report["checks"]["succeeded"] is True
    assert report["actions"][0]["code"] == 1
    assert report["actions"][0]["ok"] is True
    assert report["actions"][0]["readback_ok"] is True


def test_controller_error_code_blocks_before_writes() -> None:
    """error_code 非 0（如急停 IO 触发）时拒绝写 CO0 和使能。"""
    api = FakeApi(error_code=2)

    report = _run(api)

    assert report["checks"]["controller_error_free"] is False
    assert report["checks"]["succeeded"] is False
    assert api.calls == []
    assert report["writes_attempted"] == []


def test_preview_only_reads_without_writing() -> None:
    api = FakeApi()

    report = _run(api, preview_only=True)

    assert report["preview_only"] is True
    assert report["checks"]["succeeded"] is True
    assert report["writes_attempted"] == []
    assert api.calls == []
    assert report["before"]["versions"]["servo"]["ok"] is False


def test_preview_only_reports_gate_failure_without_writing() -> None:
    api = FakeApi(co0_function=1)

    report = _run(api, preview_only=True)

    assert report["preview_only"] is True
    assert report["checks"]["co0_general_output"] is False
    assert report["checks"]["succeeded"] is False
    assert api.calls == []


def test_co0_function_not_general_blocks_before_writes() -> None:
    api = FakeApi(co0_function=1)

    report = _run(api)

    assert report["checks"]["co0_general_output"] is False
    assert report["checks"]["succeeded"] is False
    assert api.calls == []
    assert report["writes_attempted"] == []


def test_unknown_motor_states_block_before_writes() -> None:
    api = FakeApi(motor_state_raw=[-1] * 7)

    report = _run(api)

    assert report["checks"]["motor_states_known"] is False
    assert report["checks"]["succeeded"] is False
    assert api.calls == []


def test_mixed_motor_states_block_before_writes() -> None:
    api = FakeApi(motor_state_raw=[1, 0, 0, 0, 0, 0, 0])

    report = _run(api)

    assert report["checks"]["succeeded"] is False
    assert api.calls == []


def test_already_enabled_skips_all_writes() -> None:
    api = FakeApi(motors_enabled=True)

    report = _run(api)

    assert report["already_enabled"] is True
    assert report["checks"]["succeeded"] is True
    assert api.calls == []


def test_motion_enable_failure_restores_co0() -> None:
    api = FakeApi(fail_motion_enable=True)

    report = _run(api)

    assert report["checks"]["arm_enabled"] is False
    assert report["checks"]["succeeded"] is False
    assert ("set_mode", "0") not in api.calls
    assert ("set_state", "0") not in api.calls
    assert report["restore"]["ok"] is True
    assert report["restore"]["co0_restored"] is True
    assert ("set_cgpio_digital", "0", "0") in api.calls


def test_co0_write_failure_skips_enable() -> None:
    api = FakeApi(fail_cgpio_write=True)

    report = _run(api)

    assert report["checks"]["co0_high_confirmed"] is False
    assert report["checks"]["succeeded"] is False
    assert ("motion_enable", "True") not in api.calls
    assert report["writes_attempted"] == ["set_cgpio_digital(high)"]


def test_versions_unreadable_after_enable_times_out_and_restores() -> None:
    api = FakeApi(versions_readable_after_enable=False)

    report = _run(api)

    assert report["checks"]["servo_versions_readable"] is False
    assert report["checks"]["succeeded"] is False
    assert any("did not become readable" in note for note in report["notes"])
    assert report["restore"]["ok"] is True
    assert api.calls[-2:] == [
        ("motion_enable", "False"),
        ("set_cgpio_digital", "0", "0"),
    ]


def test_restore_failure_is_reported() -> None:
    api = FakeApi(fail_motion_disable=True)

    report = _run(api)

    assert report["checks"]["arm_enabled"] is True
    assert report["checks"]["restored"] is False
    assert report["checks"]["succeeded"] is False
    assert report["restore"]["motor_disabled"] is False
    assert report["restore"]["ok"] is False


def test_preflight_failure_blocks_before_sdk_connection() -> None:
    factory = FakeFactory(FakeSession(architecture=Architecture.X86_64))
    api_calls: list[str] = []

    def api_factory(ip: str, timeout_s: float) -> Any:
        del ip, timeout_s
        api_calls.append("called")
        raise AssertionError("SDK must not be opened after a preflight failure")

    report = h.probe(
        IP,
        _config(),
        session_factory=factory,
        api_factory=api_factory,
        studio_reader=None,
        clock=FakeClock(),
        sleep=FakeClock().sleep,
    )

    assert report["checks"]["preflight_ok"] is False
    assert report["checks"]["succeeded"] is False
    assert api_calls == []
    assert factory.session.closed is True
