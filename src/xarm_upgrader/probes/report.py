"""实机诊断脚本共用的 JSON 报告投影。

``scripts/hardware_*.py`` 过去各自实现 ``_plan_summary`` / ``_batch_summary`` /
``_versions_dict`` / ``_version_text``，同一语义一旦调整就要改十几个脚本，
而且已经出现返回值漂移（例如缺失版本有的写 ``None``、有的写 ``"-"``）。
本模块把这些投影收敛为纯函数：只读领域模型，不连接设备、不打印。

脚本仍保留自己的报告外壳、人类可读输出和退出码；需要不同形状时用关键字
参数表达，不复制第二份实现。
"""

from __future__ import annotations

from typing import Any

from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.results import BatchResult
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version


def version_text(version: Version | None, *, missing: str | None = None) -> str | None:
    """把版本投影成 ``normalized`` 文本；缺失值由 ``missing`` 决定。"""
    return missing if version is None else version.normalized


def version_record(version: Version | None) -> dict[str, Any] | None:
    """把版本投影成 ``raw`` / ``normalized`` / ``parseable`` 记录。"""
    if version is None:
        return None
    return {
        "raw": version.raw,
        "normalized": version.normalized,
        "parseable": version.is_parseable,
    }


def versions_dict(
    versions: DeviceVersions,
    *,
    text: bool = True,
    missing: str | None = None,
) -> dict[str, Any]:
    """六类版本的统一投影。

    ``text=True`` 输出 normalized 字符串（升级脚本的默认形状）；
    ``text=False`` 输出完整版本记录（只读 smoke 用）。
    """

    def _value(version: Version | None) -> Any:
        return version_text(version, missing=missing) if text else version_record(version)

    return {
        "firmware": _value(versions.firmware),
        "studio": _value(versions.studio),
        "servo": [{"axis": axis.axis, "version": _value(axis.version)} for axis in versions.servo],
        "end_io": _value(versions.end_io),
        "safe": _value(versions.safe),
        "pwr": _value(versions.pwr),
    }


def identity_dict(device: DeviceInfo, *, include_architecture: bool = True) -> dict[str, Any]:
    """设备身份的稳定 JSON 投影。"""
    record: dict[str, Any] = {
        "ip": device.ip,
        "arm_sn": device.arm_sn,
        "arm_model": device.arm_model.value,
        "controller_sn": device.controller_sn,
        "controller_model": device.controller_model.value,
    }
    if include_architecture:
        record["architecture"] = device.architecture.value
    record["axis_count"] = device.axis_count
    record["device_type"] = device.device_type
    return record


def plan_item_dict(item: UpgradeItem, *, include_axis_versions: bool = False) -> dict[str, Any]:
    """单个计划模块的 JSON 投影。"""
    record: dict[str, Any] = {
        "item": item.item.value,
        "state": item.state.value,
        "current_version": version_text(item.current_version),
        "target_version": version_text(item.target_version),
        "package": (
            None
            if item.package is None
            else {
                "path": str(item.package.path),
                "sha256": item.package.sha256,
                "size_bytes": item.package.size_bytes,
            }
        ),
    }
    if include_axis_versions:
        record["axis_versions"] = [
            {"axis": axis.axis, "version": version_text(axis.version)}
            for axis in item.axis_versions
        ]
    return record


def plan_summary(plan: UpgradePlan, *, include_axis_versions: bool = False) -> dict[str, Any]:
    """升级计划的稳定 JSON 投影。"""
    return {
        "device": identity_dict(plan.device),
        "versions": versions_dict(plan.versions),
        "requires_reboot": plan.requires_reboot,
        "items": [
            plan_item_dict(item, include_axis_versions=include_axis_versions) for item in plan.items
        ],
        "notes": list(plan.notes),
        "warnings": list(plan.warnings),
    }


def batch_summary(
    batch: BatchResult,
    *,
    include_warnings: bool = True,
    include_duration: bool = True,
    include_versions: bool = True,
    missing: str | None = None,
) -> dict[str, Any]:
    """批次结果的稳定 JSON 投影。

    关键字参数只为保留各脚本既有报告形状；默认值就是生产升级脚本使用的
    完整形状。``missing`` 控制缺失版本的文本（``None`` 或 ``"-"``）。
    """
    record: dict[str, Any] = {
        "succeeded": batch.succeeded,
        "cancelled": batch.cancelled,
    }
    if include_warnings:
        record["warnings"] = list(batch.warnings)

    devices: list[dict[str, Any]] = []
    for device in batch.devices:
        device_record: dict[str, Any] = {
            "ip": device.ip,
            "state": device.state.value,
            "error_code": (None if device.error_code is None else device.error_code.value),
            "message": device.message,
        }
        if include_duration:
            device_record["duration_s"] = device.duration_s

        modules: list[dict[str, Any]] = []
        for module in device.modules:
            module_record: dict[str, Any] = {
                "item": module.item.value,
                "state": module.state.value,
            }
            if include_versions:
                module_record["current_version"] = version_text(
                    module.current_version, missing=missing
                )
                module_record["target_version"] = version_text(
                    module.target_version, missing=missing
                )
                module_record["verified_version"] = version_text(
                    module.verified_version, missing=missing
                )
            module_record["error_code"] = (
                None if module.error_code is None else module.error_code.value
            )
            module_record["message"] = module.message
            modules.append(module_record)
        device_record["modules"] = modules
        devices.append(device_record)

    record["devices"] = devices
    return record


__all__ = [
    "batch_summary",
    "identity_dict",
    "plan_item_dict",
    "plan_summary",
    "version_record",
    "version_text",
    "versions_dict",
]
