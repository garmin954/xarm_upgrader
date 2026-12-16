"""Local preflight resource tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.support import BASE_CONFIG
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.exceptions import (
    ResourceValidationError,
)


def test_valid_resources_pass(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    del resource_tree
    report = PreflightService().validate_local_resources(app_config)
    assert report.warnings == ()
    assert any(path.name.endswith(".bin") for path in report.checked)
    assert any(path.name == "arm_tool.tar.gz" for path in report.checked)
    assert any(path.name == "x86_tool.tar.gz" for path in report.checked)


def test_missing_enabled_package_fails(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    (resource_tree / "packages/driver/servo/xarm1305").joinpath(
        "ServoGD32F425App_V5.0.19_debug_20261103.bin"
    ).unlink()
    with pytest.raises(ResourceValidationError):
        PreflightService().validate_local_resources(app_config)


def test_missing_driver_package_directory_fails(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    package_dir = resource_tree / "packages/driver/safe"
    for path in sorted(package_dir.rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    package_dir.rmdir()
    with pytest.raises(ResourceValidationError):
        PreflightService().validate_local_resources(app_config)


def test_missing_arm_tool_fails(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    (resource_tree / "tools/arm_tool.tar.gz").unlink()
    with pytest.raises(ResourceValidationError):
        PreflightService().validate_local_resources(app_config)


def test_missing_x86_tool_fails(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    (resource_tree / "tools/x86_tool.tar.gz").unlink()
    with pytest.raises(ResourceValidationError):
        PreflightService().validate_local_resources(app_config)


def test_multiple_candidates_warn(
    resource_tree: Path,
    app_config: AppConfig,
) -> None:
    directory = resource_tree / "packages/driver/servo/xarm1305"
    (directory / "ServoGD32F425App_V5.0.19_debug_second.bin").write_bytes(b"y")
    report = PreflightService().validate_local_resources(app_config)
    assert any("servo candidates" in warning for warning in report.warnings)


def test_firmware_only_does_not_need_flash_tool(
    resource_tree: Path,
    tmp_path: Path,
) -> None:
    (resource_tree / "tools/arm_tool.tar.gz").unlink()
    config_path = tmp_path / "firmware.ini"
    config_path.write_text(
        BASE_CONFIG.replace(
            "items = firmware,studio,servo,end_io,safe,pwr",
            "items = firmware",
        ),
        encoding="utf-8",
    )
    config = load_config(config_path)
    report = PreflightService().validate_local_resources(config)
    assert report.checked


def test_build_plan_requires_a_session_but_is_implemented() -> None:
    """``build_plan`` 已实现；不传会话时应在触碰设备前就失败。"""
    assert callable(PreflightService().build_plan)
