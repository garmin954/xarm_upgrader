"""只读诊断脚本 collect() 的单元测试。"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "read_device_versions.py"


def _load_script() -> ModuleType:
    """按文件路径加载诊断脚本模块。"""
    spec = importlib.util.spec_from_file_location("read_device_versions", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


class FakeArm:
    """模拟 ``api.arm``；电源板方法只在这里定义。"""

    def __init__(self, power: Any) -> None:
        self._power = power

    def get_power_board_version(self) -> Any:
        return self._power


class FakeApi:
    """模拟 XArmAPI 的只读接口。

    与真实 SDK 一致：``sn`` / ``control_box_sn`` 属性在
    ``get_robot_sn()`` 调用前只有机型。
    """

    def __init__(self, **overrides: Any) -> None:
        self._values: dict[str, Any] = {
            "version_number": (2, 7, 110),
            "sn": "XS130308B22L06",
            "control_box_sn": "DG1000207A001",
            "axis": 3,
            "device_type": 7,
            "tgpio": (0, "3.1.7"),
            "power": (0, [5, 6, 11, 5, 6, 15]),
            "servo": {1: (0, "5.0.19"), 2: (0, "5.0.19"), 3: (0, "5.0.19")},
        }
        self._values.update(overrides)
        # 版本串解析路径下的属性值：只有机型
        self._sn = "XS1305"
        self._control_box_sn = "DG1000"

    @property
    def version_number(self) -> Any:
        return self._values["version_number"]

    @property
    def sn(self) -> Any:
        return self._sn

    @property
    def control_box_sn(self) -> Any:
        return self._control_box_sn

    @property
    def axis(self) -> Any:
        return self._values["axis"]

    @property
    def device_type(self) -> Any:
        return self._values["device_type"]

    @property
    def arm(self) -> FakeArm:
        return FakeArm(self._values["power"])

    def get_servo_version(self, servo_id: int) -> Any:
        return self._values["servo"][servo_id]

    def get_tgpio_version(self) -> Any:
        return self._values["tgpio"]

    def get_robot_sn(self) -> Any:
        """模拟 SDK：刷新属性为完整序列号后返回成功码。"""
        self._sn = self._values["sn"]
        self._control_box_sn = self._values["control_box_sn"]
        return (0, self._values["sn"])


def _by_name(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["name"]: item for item in report["items"]}


def test_collect_reports_all_items(script: ModuleType) -> None:
    """正常设备应读出全部项，且无错误。"""
    report = script.collect(FakeApi())

    items = _by_name(report)
    assert items["arm_sn"]["parsed"] == "XS130308B22L06"
    assert items["control_box_sn"]["parsed"] == "DG1000207A001"
    assert items["arm_model_hint"]["parsed"] == "XS1305"
    assert items["axis"]["parsed"] == 3
    assert items["device_type"]["parsed"] == 7
    assert items["firmware"]["parsed"] == "2.7.110"
    assert items["servo_1"]["parsed"] == "5.0.19"
    assert items["servo_3"]["parsed"] == "5.0.19"
    assert items["end_io"]["parsed"] == "3.1.7"
    assert items["pwr"]["parsed"] == "5.6.11"
    assert items["safe"]["parsed"] == "5.6.15"
    assert all(item["error"] is None for item in report["items"])


def test_one_failure_does_not_stop_other_items(script: ModuleType) -> None:
    """末端读取失败时，电源/安全仍应被读取。"""
    api = FakeApi(tgpio=(10, "*.*.*"))

    report = script.collect(api)

    items = _by_name(report)
    assert items["end_io"]["error"] is not None
    assert items["pwr"]["parsed"] == "5.6.11"
    assert items["safe"]["parsed"] == "5.6.15"


def test_servo_failure_is_reported_per_axis(script: ModuleType) -> None:
    """单轴失败只标记该轴，其余轴继续读取。"""
    api = FakeApi(servo={1: (0, "5.0.19"), 2: (10, "*.*.*"), 3: (0, "5.0.19")})

    report = script.collect(api)

    items = _by_name(report)
    assert items["servo_1"]["error"] is None
    assert items["servo_2"]["error"] is not None
    assert items["servo_3"]["error"] is None


def test_raw_values_are_preserved(script: ModuleType) -> None:
    """原始返回值必须完整保留，便于实机核对结构。"""
    report = script.collect(FakeApi())

    assert report["raw"]["version_number"] == [2, 7, 110]
    assert report["raw"]["power_board_version"] == [0, [5, 6, 11, 5, 6, 15]]
    assert report["raw"]["tgpio_version"] == [0, "3.1.7"]


def test_invalid_axis_skips_servo_reads(script: ModuleType) -> None:
    """轴数无效时不逐轴读取，并给出明确说明。"""
    report = script.collect(FakeApi(axis=0))

    items = _by_name(report)
    assert items["servo"]["error"] is not None
    assert "servo_1" not in items
