"""配置项公开 API 的单元测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.support import BASE_CONFIG
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.config.store import (
    get_config_items,
    get_target_versions,
    set_config_item,
    set_config_items,
)
from xarm_upgrader.domain.exceptions import ConfigurationError


def _write_config(tmp_path: Path) -> Path:
    path = tmp_path / "upgrade_config.ini"
    text = BASE_CONFIG.replace("[Versions]\n", "[Versions]\n; firmware_xarm = 2.8.2\n")
    path.write_text(text, encoding="utf-8")
    return path


def test_get_config_items_returns_sections_and_raw_values(tmp_path: Path) -> None:
    path = _write_config(tmp_path)

    items = get_config_items(path)

    assert list(items) == ["common", "Paths", "Versions"]
    assert items["common"]["items"] == "firmware,studio,servo,end_io,safe,pwr"
    assert items["common"]["reboot_wait_s"] == "180"
    assert items["Paths"]["package_root"] == "packages"
    assert items["Versions"]["servo_1305"] == "5.0.19"


def test_get_target_versions_returns_module_keyed_versions(tmp_path: Path) -> None:
    path = _write_config(tmp_path)

    versions = get_target_versions(path)

    assert versions == {
        "firmware": "2.8.2",
        "studio": "2.8.2",
        "servo": "5.0.19",
        "end_io": "3.1.7",
        "safe": "5.6.15",
        "pwr": "5.6.11",
    }


def test_default_config_path_is_upgrade_config_ini(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_config(tmp_path)
    monkeypatch.chdir(tmp_path)

    assert get_target_versions()["firmware"] == "2.8.2"
    assert get_config_items()["common"]["retry"] == "1"


def test_get_config_items_rejects_invalid_config(tmp_path: Path) -> None:
    path = tmp_path / "upgrade_config.ini"
    path.write_text(BASE_CONFIG.replace("flash_retry = 0", "flash_retry = 1"), encoding="utf-8")

    with pytest.raises(ConfigurationError):
        get_config_items(path)


def test_set_config_item_updates_value_and_preserves_comments(tmp_path: Path) -> None:
    path = _write_config(tmp_path)

    updated = set_config_item("common", "reboot_wait_s", "90", config_path=path)

    assert updated["common"]["reboot_wait_s"] == "90"
    assert load_config(path).common.reboot_wait_s == 90.0
    assert "; firmware_xarm = 2.8.2" in path.read_text(encoding="utf-8")
    assert "firmware_xarm = 2.8.2" in path.read_text(encoding="utf-8")


def test_set_config_item_adds_optional_key_and_section(tmp_path: Path) -> None:
    path = _write_config(tmp_path)

    updated = set_config_item("common", "preflight_co0", "true", config_path=path)
    assert updated["common"]["preflight_co0"] == "true"
    assert load_config(path).common.preflight_co0 is True

    updated = set_config_item("ssh", "port", "2222", config_path=path)
    assert updated["ssh"]["port"] == "2222"
    config = load_config(path)
    assert config.ssh.port == 2222
    assert config.ssh.username == "uf"


def test_set_config_item_accepts_path_and_bool_values(tmp_path: Path) -> None:
    path = _write_config(tmp_path)

    updated = set_config_item("common", "log_dir", tmp_path / "custom-log", config_path=path)
    assert updated["common"]["log_dir"] == str(tmp_path / "custom-log")
    assert load_config(path).common.log_dir == (tmp_path / "custom-log").resolve()

    set_config_item("common", "preflight_co0", False, config_path=path)
    assert load_config(path).common.preflight_co0 is False


def test_set_config_items_is_atomic_on_validation_failure(tmp_path: Path) -> None:
    path = _write_config(tmp_path)
    before = path.read_bytes()

    with pytest.raises(ConfigurationError):
        set_config_items(
            {
                "common": {"reboot_wait_s": "120"},
                "Versions": {"firmware_xarm": "bad-version"},
            },
            config_path=path,
        )

    assert path.read_bytes() == before


def test_set_config_items_applies_multiple_updates_together(tmp_path: Path) -> None:
    path = _write_config(tmp_path)

    updated = set_config_items(
        {
            "common": {"items": "firmware", "connect_timeout_s": "5"},
            "Versions": {"firmware_xarm": "2.8.1"},
        },
        config_path=path,
    )

    assert updated["common"]["items"] == "firmware"
    assert updated["common"]["connect_timeout_s"] == "5"
    assert updated["Versions"]["firmware_xarm"] == "2.8.1"
    config = load_config(path)
    assert [item.value for item in config.common.enabled_items] == ["firmware"]
    assert config.versions.target_for(config.common.enabled_items[0]).normalized == "2.8.1"


def test_set_config_item_rejects_bad_updates_without_writing(tmp_path: Path) -> None:
    path = _write_config(tmp_path)
    before = path.read_bytes()

    bad_cases = [
        ("common", "unknown_key", "x"),
        ("common", "flash_retry", "1"),
        ("common", "reboot_wait_s", "0"),
        ("Versions", "servo_1305", "bad"),
        ("common", "log_dir", "log\nnewline"),
        ("common", "ip_file", "value\rwith-newline"),
        ("bad[section]", "key", "value"),
    ]
    for section, key, value in bad_cases:
        with pytest.raises(ConfigurationError):
            set_config_item(section, key, value, config_path=path)
        assert path.read_bytes() == before, f"{section}.{key} must not modify the file"


def test_set_config_item_rejects_non_scalar_value(tmp_path: Path) -> None:
    path = _write_config(tmp_path)
    with pytest.raises(ConfigurationError):
        set_config_item("common", "retry", ["1"], config_path=path)  # type: ignore[arg-type]
