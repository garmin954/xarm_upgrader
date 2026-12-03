"""DG1000 版本读取的单元测试。"""

from __future__ import annotations

import json
from typing import Any

import pytest

from xarm_upgrader.devices.dg1000.version_reader import (
    Dg1000VersionReader,
    parse_studio_config,
)
from xarm_upgrader.devices.sdk.adapter import XArmSdkAdapter
from xarm_upgrader.domain.exceptions import DeviceReadError, VerificationError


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
            "version_number": (2, 7, 110),
            "sn": "XI130512345678",
            "control_box_sn": "DG1000ABC123",
            "axis": 3,
            "device_type": 7,
            "tgpio": (0, "3.1.7"),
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


def _reader(sdk: FakeSdk | None = None) -> tuple[Dg1000VersionReader, FakeSdk]:
    sdk = sdk or FakeSdk()
    return Dg1000VersionReader(XArmSdkAdapter(sdk)), sdk


def test_parse_studio_config() -> None:
    text = json.dumps({"version": "2.8.2", "other": 1})
    assert parse_studio_config(text).normalized == "2.8.2"


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        '{"version": ""}',
        '{"version": null}',
        '{"other": "2.8.2"}',
        '{"version": "v2.8.2"}',
    ],
)
def test_parse_studio_config_rejects_bad_input(text: str) -> None:
    """缺少、空值或不可解析的 version 必须报错，不能猜测。"""
    with pytest.raises(DeviceReadError):
        parse_studio_config(text)


def test_read_all_versions() -> None:
    """正常设备应读出六类版本。"""
    reader, _ = _reader()

    result = reader.read(studio_reader=lambda: '{"version": "2.8.2"}')

    versions = result.versions
    assert versions.firmware is not None and versions.firmware.normalized == "2.7.110"
    assert versions.studio is not None and versions.studio.normalized == "2.8.2"
    assert [item.axis for item in versions.servo] == [1, 2, 3]
    assert versions.end_io is not None and versions.end_io.normalized == "3.1.7"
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

    result = reader.read(studio_reader=lambda: "not json")

    assert result.versions.studio is None
    assert len(result.warnings) == 1
    assert "Studio config" in result.warnings[0]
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


def test_read_strict_raises_on_studio_warning() -> None:
    """复检模式不允许把 Studio 读取失败当作通过。"""
    reader, _ = _reader()

    with pytest.raises(VerificationError):
        reader.read_strict(studio_reader=lambda: "not json")


def test_read_strict_returns_versions_when_all_ok() -> None:
    reader, _ = _reader()

    versions = reader.read_strict(studio_reader=lambda: '{"version": "2.8.2"}')

    assert versions.studio is not None and versions.studio.normalized == "2.8.2"
