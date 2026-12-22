"""SDK 只读适配器的单元测试。"""

from __future__ import annotations

from typing import Any

import pytest

from xarm_upgrader.devices.sdk.adapter import XArmSdkAdapter
from xarm_upgrader.domain.exceptions import DeviceReadError


class FakeArm:
    """模拟 ``api.arm``；``get_power_board_version`` 只在这里定义。"""

    def __init__(self, power_board: Any) -> None:
        self._power_board = power_board

    def get_power_board_version(self) -> Any:
        return self._power_board


class FakeSdk:
    """按 SDK 1.18.11 的返回结构构造的假对象。

    关键点：

    * ``get_power_board_version`` **不在** ``XArmAPI`` 包装类上，
      只能通过 ``api.arm`` 调用；
    * ``sn`` / ``control_box_sn`` 属性在版本串解析路径下只有机型
      （``XI1305`` / ``DG1000``），完整 SN 必须经 ``get_robot_sn()``
      刷新后才可读。
    """

    def __init__(self, **overrides: Any) -> None:
        self._version_number: Any = (2, 7, 110)
        self._full_arm_sn: Any = "XS130308B22L06"
        self._full_control_box_sn: Any = "DG1000207A001"
        self._robot_sn_code: Any = (0, "XS130308B22L06")
        self._axis: Any = 3
        self._device_type: Any = 7
        self._servo: dict[int, Any] = {
            1: (0, "5.0.19"),
            2: (0, "5.0.19"),
            3: (0, "5.0.19"),
        }
        self._tgpio: Any = (0, "3.1.7")
        self._power_board: Any = (0, [5, 6, 11, 5, 6, 15])
        self._motor_enable_states: Any = (0, 0, 0, -1, -1, -1, -1, -1)
        self._state: Any = 0
        self._mode: Any = 0
        self._error_code: Any = 0
        self._warn_code: Any = 0
        for key, value in overrides.items():
            setattr(self, f"_{key}", value)
        # 模拟版本串解析后的属性值：只有机型
        self._sn: Any = "XI1305"
        self._control_box_sn: Any = "DG1000"
        self.robot_sn_calls = 0

    @property
    def version_number(self) -> Any:
        return self._version_number

    @property
    def sn(self) -> Any:
        return self._sn

    @property
    def control_box_sn(self) -> Any:
        return self._control_box_sn

    @property
    def axis(self) -> Any:
        return self._axis

    @property
    def device_type(self) -> Any:
        return self._device_type

    @property
    def motor_enable_states(self) -> Any:
        return self._motor_enable_states

    @property
    def state(self) -> Any:
        return self._state

    @property
    def mode(self) -> Any:
        return self._mode

    @property
    def error_code(self) -> Any:
        return self._error_code

    @property
    def warn_code(self) -> Any:
        return self._warn_code

    @property
    def arm(self) -> FakeArm:
        return FakeArm(self._power_board)

    def get_servo_version(self, servo_id: int) -> Any:
        return self._servo[servo_id]

    def get_tgpio_version(self) -> Any:
        return self._tgpio

    def get_robot_sn(self) -> Any:
        """模拟 SDK 行为：刷新属性后返回 ``(code, sn)``。"""
        self.robot_sn_calls += 1
        if self._robot_sn_code[0] == 0:
            self._sn = self._full_arm_sn
            self._control_box_sn = self._full_control_box_sn
        return self._robot_sn_code


def test_read_firmware_version_from_triple() -> None:
    """固件版本来自 version_number 三元组。"""
    adapter = XArmSdkAdapter(FakeSdk())

    version = adapter.read_firmware_version()

    assert version.normalized == "2.7.110"
    assert version.raw == "2.7.110"


def test_read_identity_fields() -> None:
    """SN 必须经 get_robot_sn 刷新，不能直接读只有机型的属性。"""
    sdk = FakeSdk()
    adapter = XArmSdkAdapter(sdk)

    assert adapter.read_arm_sn() == "XS130308B22L06"
    assert adapter.read_control_box_sn() == "DG1000207A001"
    assert adapter.read_axis_count() == 3
    assert adapter.read_device_type() == 7
    assert sdk.robot_sn_calls == 2


def test_sn_property_alone_is_model_not_serial() -> None:
    """回归：未调用 get_robot_sn 时，属性只有机型，不能当 SN 使用。"""
    sdk = FakeSdk()
    assert sdk.sn == "XI1305"
    assert sdk.control_box_sn == "DG1000"

    XArmSdkAdapter(sdk).read_arm_sn()

    assert sdk.sn == "XS130308B22L06"


def test_get_robot_sn_failure_raises() -> None:
    """get_robot_sn 返回非 0 时必须报错，不能退回机型字符串。"""
    sdk = FakeSdk(robot_sn_code=(1, ""))

    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(sdk).read_arm_sn()


def test_read_servo_versions_iterates_to_axis_count() -> None:
    """关节版本按 axis 逐轴读取，返回有序元组。"""
    adapter = XArmSdkAdapter(FakeSdk())

    versions = adapter.read_servo_versions()

    assert [(item.axis, item.version.normalized) for item in versions] == [
        (1, "5.0.19"),
        (2, "5.0.19"),
        (3, "5.0.19"),
    ]


def test_servo_error_code_raises() -> None:
    """任一轴返回非 0 必须失败，不能跳过。"""
    sdk = FakeSdk()
    sdk._servo[2] = (10, "*.*.*")

    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(sdk).read_servo_versions()


def test_servo_error_code_hints_to_check_controller_error() -> None:
    """非 code 10 的读取失败提示检查控制器错误状态。"""
    sdk = FakeSdk()
    sdk._servo[1] = (2, "*.*.*")

    with pytest.raises(DeviceReadError) as caught:
        XArmSdkAdapter(sdk).read_servo_versions()

    message = str(caught.value)
    assert "code 2" in message
    assert "controller error" in message
    assert "error_code" in message


def test_servo_code_10_checks_controller_error() -> None:
    """code 10 表示控制器返回错误；停止/断使能不影响读取关节版本。"""
    sdk = FakeSdk()
    sdk._servo[1] = (10, "*.*.*")

    with pytest.raises(DeviceReadError) as caught:
        XArmSdkAdapter(sdk).read_servo_versions()

    message = str(caught.value)
    assert "code 10" in message
    assert "Stopped and disabled states do not prevent reading servo versions" in message
    assert "controller error" in message
    assert "error_code" in message
    assert "emergency stop" not in message
    assert "motion enable off" not in message


def test_servo_absent_sentinel_raises() -> None:
    """code 为 0 但版本是 ``*.*.*`` 同样不可用，并提示检查控制器错误。"""
    sdk = FakeSdk()
    sdk._servo[1] = (0, "*.*.*")

    with pytest.raises(DeviceReadError) as caught:
        XArmSdkAdapter(sdk).read_servo_versions()

    message = str(caught.value)
    assert "not a parseable version" in message
    assert "controller error" in message
    assert "error_code" in message


def test_end_io_version_and_absent_sentinel() -> None:
    """末端版本正常解析；读取失败时提示检查控制器错误。"""
    adapter = XArmSdkAdapter(FakeSdk())
    assert adapter.read_end_io_version().normalized == "3.1.7"

    failing = XArmSdkAdapter(FakeSdk(tgpio=(10, "*.*.*")))
    with pytest.raises(DeviceReadError) as caught:
        failing.read_end_io_version()
    assert "code 10" in str(caught.value)
    assert "controller error" in str(caught.value)
    assert "error_code" in str(caught.value)

    absent = XArmSdkAdapter(FakeSdk(tgpio=(0, "*.*.*")))
    with pytest.raises(DeviceReadError) as caught:
        absent.read_end_io_version()
    assert "not a parseable version" in str(caught.value)
    assert "controller error" in str(caught.value)
    assert "error_code" in str(caught.value)


def test_power_and_safe_split_first_and_last_three() -> None:
    """电源取前三位，安全取后三位。"""
    power, safe = XArmSdkAdapter(FakeSdk()).read_power_and_safe_versions()

    assert power.normalized == "5.6.11"
    assert safe.normalized == "5.6.15"


def test_power_board_read_from_arm_attribute() -> None:
    """电源/安全必须通过 api.arm 读取，因为包装类没有该方法。"""
    power, safe = XArmSdkAdapter(FakeSdk()).read_power_and_safe_versions()

    assert power.normalized == "5.6.11"
    assert safe.normalized == "5.6.15"


def test_power_board_missing_everywhere_raises_device_read_error() -> None:
    """SDK 与 .arm 都没有该方法时抛 DeviceReadError，不抛 AttributeError。"""

    class NoArmSdk(FakeSdk):
        @property
        def arm(self) -> Any:
            return None

    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(NoArmSdk()).read_power_and_safe_versions()


def test_power_board_falls_back_to_sdk_wrapper() -> None:
    """若后续 SDK 把方法提到包装类上，也应能读取。"""

    class WrapperSdk(FakeSdk):
        @property
        def arm(self) -> Any:
            return None

        def get_power_board_version(self) -> Any:
            return (0, [5, 6, 11, 5, 6, 15])

    power, safe = XArmSdkAdapter(WrapperSdk()).read_power_and_safe_versions()

    assert power.normalized == "5.6.11"
    assert safe.normalized == "5.6.15"


def test_power_board_wrong_length_raises() -> None:
    """返回字段数不是 6 时必须报错。"""
    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(FakeSdk(power_board=(0, [5, 6, 11]))).read_power_and_safe_versions()


def test_power_board_non_integer_part_raises() -> None:
    """字段不是整数时不得静默转换。"""
    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(
            FakeSdk(power_board=(0, [5, 6, "11", 5, 6, 15]))
        ).read_power_and_safe_versions()


def test_servo_error_code_payload_not_parsed() -> None:
    """非 0 code 的 payload 不参与解析，错误指向 code。"""
    with pytest.raises(DeviceReadError) as caught:
        XArmSdkAdapter(FakeSdk(tgpio=(9, "3.1.7"))).read_end_io_version()
    assert "code 9" in str(caught.value)


def test_axis_count_must_be_positive_int() -> None:
    """轴数非法时阻断，避免按错误数量读取。"""
    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(FakeSdk(axis=0)).read_axis_count()
    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(FakeSdk(axis="7")).read_axis_count()


def test_sn_must_be_non_empty_string() -> None:
    """空 SN 或非字符串 SN 直接报错。"""
    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(FakeSdk(full_arm_sn="")).read_arm_sn()
    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(FakeSdk(full_control_box_sn=None)).read_control_box_sn()


def test_read_driver_versions_combines_all_boards() -> None:
    """四类驱动版本一次性组合，字段与 SDK 语义一致。"""
    versions = XArmSdkAdapter(FakeSdk()).read_driver_versions()

    assert [item.axis for item in versions.servo] == [1, 2, 3]
    assert versions.end_io is not None and versions.end_io.normalized == "3.1.7"
    assert versions.pwr is not None and versions.pwr.normalized == "5.6.11"
    assert versions.safe is not None and versions.safe.normalized == "5.6.15"


def test_unexpected_servo_structure_raises() -> None:
    """SDK 返回结构异常时抛 DeviceReadError，而不是 AttributeError。"""
    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(FakeSdk(servo={1: "5.0.19"})).read_servo_versions()


def test_motor_enable_states_cover_axes_one_to_n() -> None:
    """只取轴 1..N；第 8 位的保留值与 -1 不应影响前 N 轴。"""
    sdk = FakeSdk(motor_enable_states=(1, 0, 1, -1, -1, -1, -1, -1))

    states = XArmSdkAdapter(sdk).read_motor_enable_states()

    assert states == (True, False, True)


def test_motor_enable_unknown_value_raises() -> None:
    """``-1`` 表示上报未到达，不能猜成断使能。"""
    sdk = FakeSdk(motor_enable_states=(0, -1, 0, -1, -1, -1, -1, -1))

    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(sdk).read_motor_enable_states()


def test_motor_enable_short_sequence_raises() -> None:
    """状态序列必须覆盖全部轴。"""
    sdk = FakeSdk(motor_enable_states=(0, 0))

    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(sdk).read_motor_enable_states()


def test_motor_enable_accepts_booleans() -> None:
    """SDK 某些版本可能返回 bool；同样按使能状态处理。"""
    sdk = FakeSdk(motor_enable_states=(False, True, False, -1, -1, -1, -1, -1))

    assert XArmSdkAdapter(sdk).read_motor_enable_states() == (False, True, False)


def test_read_controller_status_returns_integer_fields() -> None:
    sdk = FakeSdk(state=4, mode=1, error_code=0, warn_code=2)

    status = XArmSdkAdapter(sdk).read_controller_status()

    assert (status.state, status.mode, status.error_code, status.warn_code) == (
        4,
        1,
        0,
        2,
    )


def test_read_controller_status_rejects_missing_or_non_integer_field() -> None:
    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(FakeSdk(state="0")).read_controller_status()
    with pytest.raises(DeviceReadError):
        XArmSdkAdapter(FakeSdk(mode=None)).read_controller_status()
