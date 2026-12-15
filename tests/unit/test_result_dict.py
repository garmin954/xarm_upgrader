"""公开升级结果的 dict 投影、设备身份与 Servo 逐轴版本测试。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from xarm_upgrader.domain.enums.device import ArmModel, ControllerModel
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.models.device import AxisVersion
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.results import BatchResult, DeviceUpgradeResult, ModuleResult


def _axes(version: str, *, count: int = 2) -> tuple[AxisVersion, ...]:
    parsed = Version.parse(version)
    return tuple(AxisVersion(axis=axis, version=parsed) for axis in range(1, count + 1))


def _started() -> datetime:
    return datetime(2026, 12, 15, 8, 0, 0, tzinfo=timezone.utc)


def _device_result() -> DeviceUpgradeResult:
    started = _started()
    return DeviceUpgradeResult(
        ip="192.168.1.101",
        state=DeviceState.SUCCESS,
        modules=(
            ModuleResult(
                item=UpgradeItemType.FIRMWARE,
                state=ModuleState.VERIFIED,
                current_version=Version.parse("2.7.110"),
                target_version=Version.parse("2.8.2"),
                verified_version=Version.parse("2.8.2"),
            ),
            ModuleResult(
                item=UpgradeItemType.SERVO,
                state=ModuleState.VERIFIED,
                current_version=Version.parse("5.0.14"),
                target_version=Version.parse("5.0.19"),
                verified_version=Version.parse("5.0.19"),
                current_axis_versions=_axes("5.0.14"),
                verified_axis_versions=_axes("5.0.19"),
            ),
        ),
        arm_sn="XS130512345678",
        arm_model=ArmModel.XS1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        started_at=started,
        finished_at=started + timedelta(seconds=12.5),
    )


def test_device_result_to_dict_includes_identity_versions_duration_and_reason() -> None:
    record = _device_result().to_dict()

    assert record["ip"] == "192.168.1.101"
    assert record["arm_sn"] == "XS130512345678"
    assert record["arm_model"] == "XS1305"
    assert record["controller_sn"] == "DG100022050L01"
    assert record["controller_model"] == "DG1000"
    assert record["state"] == "SUCCESS"
    assert record["succeeded"] is True
    assert record["duration_s"] == 12.5
    assert record["message"] is None
    assert record["started_at"] == "2026-12-15T08:00:00+00:00"
    assert record["finished_at"] == "2026-12-15T08:00:12.500000+00:00"


def test_module_result_to_dict_projects_scalar_and_per_axis_versions() -> None:
    device = _device_result().to_dict()
    firmware, servo = device["modules"]

    assert firmware == {
        "item": "firmware",
        "state": "VERIFIED",
        "current_version": "2.7.110",
        "target_version": "2.8.2",
        "verified_version": "2.8.2",
        "current_axis_versions": [],
        "verified_axis_versions": [],
        "error_code": None,
        "message": None,
        "output_tail": [],
    }
    assert servo["current_axis_versions"] == [
        {"axis": 1, "version": "5.0.14"},
        {"axis": 2, "version": "5.0.14"},
    ]
    assert servo["verified_axis_versions"] == [
        {"axis": 1, "version": "5.0.19"},
        {"axis": 2, "version": "5.0.19"},
    ]


def test_batch_result_to_device_dicts_returns_per_device_list() -> None:
    batch = BatchResult(devices=(_device_result(),))

    records = batch.to_device_dicts()

    assert isinstance(records, list)
    assert len(records) == 1
    assert records[0]["ip"] == "192.168.1.101"
    assert records[0]["modules"][1]["current_axis_versions"][0]["version"] == "5.0.14"


def test_batch_result_to_dict_is_json_serializable() -> None:
    started = _started()
    batch = BatchResult(
        devices=(_device_result(),),
        started_at=started,
        finished_at=started + timedelta(seconds=15),
        warnings=("example warning",),
    )

    record = batch.to_dict()

    assert record["succeeded"] is True
    assert record["cancelled"] is False
    assert record["duration_s"] == 15.0
    assert record["warnings"] == ["example warning"]
    assert record["devices"][0]["arm_sn"] == "XS130512345678"
    json.dumps(record)


def test_failure_result_serializes_error_code_and_missing_identity() -> None:
    result = DeviceUpgradeResult(
        ip="192.168.1.102",
        state=DeviceState.BLOCKED,
        error_code=ErrorCode.DEVICE_IDENTITY_INVALID,
        message="arm SN is invalid (stage: identity)",
    )

    record = result.to_dict()

    assert record["arm_sn"] is None
    assert record["arm_model"] is None
    assert record["controller_sn"] is None
    assert record["controller_model"] is None
    assert record["error_code"] == "DEVICE_IDENTITY_INVALID"
    assert record["message"] == "arm SN is invalid (stage: identity)"
    assert record["duration_s"] is None


def test_public_results_export_device_model_enums() -> None:
    import xarm_upgrader as sdk
    from xarm_upgrader import results as public_results

    assert public_results.ArmModel is ArmModel
    assert public_results.ControllerModel is ControllerModel
    assert sdk.ArmModel is ArmModel
    assert sdk.ControllerModel is ControllerModel
