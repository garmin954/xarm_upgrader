"""Public API validation and skeleton behavior tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from xarm_upgrader.api import run_upgrade
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.exceptions import (
    ConfigurationError,
    UpgradeNotImplementedError,
)


def test_api_stops_before_device_io(app_config: AppConfig, resource_tree: Path) -> None:
    del resource_tree
    with pytest.raises(UpgradeNotImplementedError) as caught:
        run_upgrade(config=app_config)
    assert caught.value.stage == "batch"


def test_explicit_string_ip_is_accepted(app_config: AppConfig) -> None:
    with pytest.raises(UpgradeNotImplementedError):
        run_upgrade("192.168.1.50", config=app_config)


def test_invalid_ip_fails_before_batch(app_config: AppConfig) -> None:
    with pytest.raises(ConfigurationError):
        run_upgrade(["not-an-ip"], config=app_config)


def test_empty_ip_file_fails_before_batch(
    app_config: AppConfig,
    tmp_path: Path,
) -> None:
    empty = tmp_path / "empty-ips.txt"
    empty.write_text("# no addresses\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        run_upgrade(ip_file=empty, config=app_config)


def test_explicit_ip_overrides_empty_file(
    app_config: AppConfig,
    tmp_path: Path,
) -> None:
    empty = tmp_path / "empty-ips.txt"
    empty.write_text("# no addresses\n", encoding="utf-8")
    with pytest.raises(UpgradeNotImplementedError):
        run_upgrade(["192.168.1.60"], ip_file=empty, config=app_config)
