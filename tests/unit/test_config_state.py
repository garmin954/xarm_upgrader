"""配置状态 owner 单元测试：快照、持久化与内联配置边界。"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.support import BASE_CONFIG
from xarm_upgrader.config.loader import load_config, load_config_text
from xarm_upgrader.config.state import ConfigState
from xarm_upgrader.domain.exceptions import ConfigurationError


def test_state_updates_snapshot_and_file_together(config_file: Path) -> None:
    state = ConfigState.load(config_file)
    assert state.file_backed is True

    sections = state.set_item("Versions", "firmware_xarm", "2.8.1")

    assert sections["Versions"]["firmware_xarm"] == "2.8.1"
    assert state.config.target_versions()["firmware"] == "2.8.1"
    assert state.target_versions()["firmware"] == "2.8.1"
    assert load_config(config_file).target_versions()["firmware"] == "2.8.1"
    assert state.get_items()["common"]["retry"] == "1"


def test_state_keeps_snapshot_and_file_on_atomic_failure(config_file: Path) -> None:
    state = ConfigState.load(config_file)
    before_bytes = config_file.read_bytes()
    before_config = state.config

    with pytest.raises(ConfigurationError):
        state.set_items(
            {
                "common": {"reboot_wait_s": "120"},
                "Versions": {"firmware_xarm": "bad-version"},
            }
        )

    assert state.config is before_config
    assert config_file.read_bytes() == before_bytes


def test_inline_config_is_read_only_for_config_items(tmp_path: Path) -> None:
    config = load_config_text(BASE_CONFIG, source=tmp_path / "script.py", project_root=tmp_path)
    state = ConfigState.load(config)

    assert state.file_backed is False
    assert state.target_versions()["firmware"] == "2.8.2"
    with pytest.raises(ConfigurationError, match="inline configuration"):
        state.get_items()
    with pytest.raises(ConfigurationError, match="inline configuration"):
        state.set_item("common", "retry", "2")
    assert state.config is config
