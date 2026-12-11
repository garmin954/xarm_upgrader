"""xArm 控制器（Lite6/DG1000）版本读取的单元测试。"""

from __future__ import annotations

import socket
from typing import Any

import pytest

from xarm_upgrader.devices.sdk.adapter import XArmSdkAdapter
from xarm_upgrader.devices.xarm_controller.studio_ws import (
    _parse_studio_info,
    read_studio_version,
)
from xarm_upgrader.devices.xarm_controller.version_reader import XArmControllerVersionReader
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import DeviceReadError
from xarm_upgrader.domain.models.version import Version


class FakeArm:
    """模拟 ``api.arm``；电源板方法只在这里定义。"""

    def __init__(self, power_board: Any = (0, [5, 6, 11, 5, 6, 15])) -> None:
        self._power_board = power_board
        self.calls = 0

    def get_power_board_version(self) -> Any:
        self.calls += 1
        return self._power_board


class FakeSdk:
    """按 SDK 1.18.11 结构构造的假 SDK，记录调用次数。"""

    def __init__(self, **overrides: Any) -> None:
        self._values: dict[str, Any] = {
            "version_number": (2, 8, 2),
            "sn": "XI130504F56A13",
            "control_box_sn": "DG100022050L01",
            "axis": 3,
            "device_type": 6,
            "tgpio": (0, "3.1.6"),
            "servo": {1: (0, "5.0.19"), 2: (0, "5.0.19"), 3: (0, "5.0.19")},
        }
        self._values.update(overrides)
        self.power_board = FakeArm()
        self.servo_calls: list[int] = []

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
        return self.power_board

    def get_servo_version(self, servo_id: int) -> Any:
        self.servo_calls.append(servo_id)
        return self._values["servo"][servo_id]

    def get_tgpio_version(self) -> Any:
        return self._values["tgpio"]

    def get_robot_sn(self) -> Any:
        return (0, self._values["sn"])


def _reader(sdk: FakeSdk | None = None) -> tuple[XArmControllerVersionReader, FakeSdk]:
    sdk = sdk or FakeSdk()
    return XArmControllerVersionReader(XArmSdkAdapter(sdk)), sdk


# --- Studio WebSocket 响应解析 ---------------------------------------------


def test_parse_studio_info_real_sample() -> None:
    """实机样本：get_studio_info 响应中的 data.version 即 Studio 版本。"""
    message = {
        "type": "response",
        "id": 1,
        "code": 0,
        "data": {
            "version": "2.8.2",
            "xArmCoreVersion": "1.9.10",
            "xArmJediVersion": "1.3.0",
            "xArmDaemonVersion": "1.3.0",
            "xArmStudioVersion": None,
            "xArmPythonSDKVersion": "1.9.10",
            "studioLanguage": "CN",
        },
    }

    assert _parse_studio_info(message).normalized == "2.8.2"


@pytest.mark.parametrize(
    "message",
    [
        {"type": "response", "id": 1},
        {"type": "response", "id": 1, "data": {}},
        {"type": "response", "id": 1, "data": {"version": ""}},
        {"type": "response", "id": 1, "data": {"version": None}},
        {"type": "response", "id": 1, "data": {"version": "v2.8.2"}},
        {"type": "response", "id": 1, "data": "not-a-dict"},
    ],
)
def test_parse_studio_info_rejects_bad_input(message: dict[str, Any]) -> None:
    """缺少、空值或不可解析的 version 必须报错，不能猜测。"""
    with pytest.raises(DeviceReadError):
        _parse_studio_info(message)


def test_parse_studio_info_ignores_null_sub_versions() -> None:
    """xArmStudioVersion 为 null 不影响 data.version 的读取。

    实机样本中 xArmStudioVersion 为 null，但 data.version 是有效的 2.8.2。
    """
    message = {
        "type": "response",
        "id": 1,
        "data": {"version": "2.8.2", "xArmStudioVersion": None},
    }

    assert _parse_studio_info(message).normalized == "2.8.2"


# --- 读取编排 ---------------------------------------------------------------


def test_read_all_versions() -> None:
    """正常设备应读出六类版本。"""
    reader, _ = _reader()

    result = reader.read(studio_reader=lambda: Version.parse("2.8.2"))

    versions = result.versions
    assert versions.firmware is not None and versions.firmware.normalized == "2.8.2"
    assert versions.studio is not None and versions.studio.normalized == "2.8.2"
    assert [item.axis for item in versions.servo] == [1, 2, 3]
    assert versions.end_io is not None and versions.end_io.normalized == "3.1.6"
    assert versions.pwr is not None and versions.pwr.normalized == "5.6.11"
    assert versions.safe is not None and versions.safe.normalized == "5.6.15"
    assert result.warnings == ()


def test_power_board_read_once_per_call() -> None:
    """电源/安全来自同一次读取，不应重复请求 SDK。"""
    reader, sdk = _reader()

    reader.read()

    assert sdk.power_board.calls == 1


def test_servo_read_once_per_axis() -> None:
    """每个轴只读一次。"""
    reader, sdk = _reader()

    reader.read()

    assert sdk.servo_calls == [1, 2, 3]


def test_studio_failure_becomes_warning() -> None:
    """Studio 读取失败只记录警告，不阻断其他模块。"""
    reader, _ = _reader()

    def failing_studio() -> Version:
        raise DeviceReadError("studio unreachable", stage="versions")

    result = reader.read(studio_reader=failing_studio)

    assert result.versions.studio is None
    assert len(result.warnings) == 1
    assert "studio unreachable" in result.warnings[0]
    assert result.versions.firmware is not None


def test_studio_skipped_when_not_enabled() -> None:
    """未传 studio_reader 时不读 Studio，也不产生警告。"""
    reader, _ = _reader()

    result = reader.read()

    assert result.versions.studio is None
    assert result.warnings == ()


def test_driver_read_failure_raises() -> None:
    """驱动读取失败必须抛错，不能返回部分结果。"""
    reader, _ = _reader(FakeSdk(tgpio=(10, "*.*.*")))

    with pytest.raises(DeviceReadError):
        reader.read()


# --- 按启用模块限定读取范围 -------------------------------------------------


@pytest.mark.parametrize("item", [UpgradeItemType.SAFE, UpgradeItemType.PWR])
def test_safe_or_pwr_scope_skips_servo_and_end_io(item: UpgradeItemType) -> None:
    """Safe/PWR 升级不需要关节/末端版本，不能因 code 10 阻断。

    servo 映射为空且 tgpio 返回 code 10：若读取范围没有生效，测试会直接
    失败，而不是等到真机上才发现。
    """
    sdk = FakeSdk(servo={}, tgpio=(10, "*.*.*"))
    reader = XArmControllerVersionReader(XArmSdkAdapter(sdk), items={item})

    result = reader.read()

    assert sdk.servo_calls == []
    assert sdk.power_board.calls == 1
    assert result.versions.servo == ()
    assert result.versions.end_io is None
    assert result.versions.firmware is None
    assert result.versions.safe is not None and result.versions.safe.normalized == "5.6.15"
    assert result.versions.pwr is not None and result.versions.pwr.normalized == "5.6.11"


def test_servo_scope_skips_firmware_power_and_end_io() -> None:
    """Servo 升级只需要各轴版本。"""
    sdk = FakeSdk(tgpio=(10, "*.*.*"))
    reader = XArmControllerVersionReader(
        XArmSdkAdapter(sdk),
        items={UpgradeItemType.SERVO},
    )

    result = reader.read()

    assert sdk.servo_calls == [1, 2, 3]
    assert sdk.power_board.calls == 0
    assert [axis.axis for axis in result.versions.servo] == [1, 2, 3]
    assert result.versions.firmware is None
    assert result.versions.end_io is None
    assert result.versions.safe is None and result.versions.pwr is None


def test_end_io_scope_skips_servo_and_power() -> None:
    """End IO 升级只需要末端版本。"""
    sdk = FakeSdk(servo={})
    reader = XArmControllerVersionReader(
        XArmSdkAdapter(sdk),
        items={UpgradeItemType.END_IO},
    )

    result = reader.read()

    assert sdk.servo_calls == []
    assert sdk.power_board.calls == 0
    assert result.versions.end_io is not None and result.versions.end_io.normalized == "3.1.6"
    assert result.versions.servo == ()
    assert result.versions.safe is None and result.versions.pwr is None


def test_studio_is_not_read_when_out_of_scope() -> None:
    """Studio 不在读取范围时不得建立 WebSocket 连接。"""
    sdk = FakeSdk()
    reader = XArmControllerVersionReader(
        XArmSdkAdapter(sdk),
        items={UpgradeItemType.FIRMWARE},
    )

    def must_not_be_called() -> Version:
        raise AssertionError("studio reader must not be called when Studio is not enabled")

    result = reader.read(studio_reader=must_not_be_called)

    assert result.versions.studio is None
    assert result.versions.firmware is not None
    assert sdk.power_board.calls == 0
    assert sdk.servo_calls == []


def test_read_strict_raises_on_studio_warning() -> None:
    """复检模式不允许把 Studio 读取失败当作通过；错误族与 session 一致。"""
    reader, _ = _reader()

    def failing_studio() -> Version:
        raise DeviceReadError("studio unreachable", stage="versions")

    with pytest.raises(DeviceReadError):
        reader.read(strict=True, studio_reader=failing_studio)


def test_read_strict_returns_versions_when_all_ok() -> None:
    reader, _ = _reader()

    result = reader.read(strict=True, studio_reader=lambda: Version.parse("2.8.2"))

    assert result.versions.studio is not None
    assert result.versions.studio.normalized == "2.8.2"
    assert result.warnings == ()


# --- WebSocket 连接失败路径 -------------------------------------------------


def test_studio_ws_connect_failure_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """连接失败必须抛 DeviceReadError，不猜测版本。"""

    def failing_connect(*args: object, **kwargs: object) -> socket.socket:
        raise OSError("connection refused")

    monkeypatch.setattr(socket, "create_connection", failing_connect)

    with pytest.raises(DeviceReadError):
        read_studio_version("192.168.1.76")


def test_studio_ws_requires_positive_timeout() -> None:
    with pytest.raises(DeviceReadError):
        read_studio_version("192.168.1.76", timeout_s=0)
