"""Configuration loader validation tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.support import BASE_CONFIG
from xarm_upgrader.config.constants import COMMAND_TIMEOUT_S
from xarm_upgrader.config.loader import load_config, load_config_text
from xarm_upgrader.domain.enums.device import ArmModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import ConfigurationError


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "upgrade_config.ini"
    path.write_text(text, encoding="utf-8")
    return path


def test_valid_config_loads_expected_values(config_file: Path, tmp_path: Path) -> None:
    config = load_config(config_file)
    assert config.root == tmp_path.resolve()
    assert config.common.ip_file == (tmp_path / "ips.txt").resolve()
    assert config.common.enabled_items[0] is UpgradeItemType.FIRMWARE
    assert config.common.preflight_co0 is False
    assert config.paths.package_root == (tmp_path / "packages").resolve()
    assert config.versions.target_for(UpgradeItemType.SERVO).raw == "5.0.19"
    assert config.ssh.port == 22
    assert config.ssh.username == "uf"


def test_unknown_common_key_rejected(tmp_path: Path) -> None:
    text = BASE_CONFIG.replace("retry = 1", "retry = 1\nsurprise = yes")
    path = _write(tmp_path, text)
    with pytest.raises(ConfigurationError):
        load_config(path)


def test_command_timeout_is_not_a_config_key(tmp_path: Path) -> None:
    """command_timeout_s 不允许写入配置；驱动重试使用 common.retry。"""
    text = BASE_CONFIG.replace("retry = 1", "retry = 1\ncommand_timeout_s = 60")
    path = _write(tmp_path, text)
    with pytest.raises(ConfigurationError, match="unknown keys"):
        load_config(path)

    assert COMMAND_TIMEOUT_S > 0


def test_retry_allows_production_default_attempt_count(tmp_path: Path) -> None:
    """retry=4 对应总尝试 5 次，覆盖旧生产工具 3 软 + 2 硬的最大次数。"""
    text = BASE_CONFIG.replace("retry = 1", "retry = 4")
    config = load_config(_write(tmp_path, text))
    assert config.common.retry == 4


def test_preflight_co0_parses_true(tmp_path: Path) -> None:
    text = BASE_CONFIG.replace(
        "retry = 1",
        "retry = 1\npreflight_co0 = true",
    )
    config = load_config(_write(tmp_path, text))
    assert config.common.preflight_co0 is True


def test_preflight_co0_rejects_non_boolean(tmp_path: Path) -> None:
    text = BASE_CONFIG.replace(
        "retry = 1",
        "retry = 1\npreflight_co0 = maybe",
    )
    path = _write(tmp_path, text)
    with pytest.raises(ConfigurationError, match="must be true/false"):
        load_config(path)


def test_allow_arm_models_defaults_to_empty(config_file: Path) -> None:
    assert load_config(config_file).common.allow_arm_models == frozenset()


def test_allow_arm_models_parses_recognized_models(tmp_path: Path) -> None:
    text = BASE_CONFIG.replace(
        "retry = 1",
        "retry = 1\nallow_arm_models = XI1305, xf1305",
    )
    config = load_config(_write(tmp_path, text))

    assert config.common.allow_arm_models == frozenset({ArmModel.XI1305, ArmModel.XF1305})


def test_unknown_allow_arm_model_rejected(tmp_path: Path) -> None:
    text = BASE_CONFIG.replace(
        "retry = 1",
        "retry = 1\nallow_arm_models = XI9999",
    )
    path = _write(tmp_path, text)

    with pytest.raises(ConfigurationError, match="unknown arm model"):
        load_config(path)


def test_unknown_section_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path, BASE_CONFIG + "\n[extra]\nkey = value\n")
    with pytest.raises(ConfigurationError):
        load_config(path)


def test_missing_enabled_target_rejected(tmp_path: Path) -> None:
    text = BASE_CONFIG.replace("servo_1305 = 5.0.19\n", "")
    path = _write(tmp_path, text)
    with pytest.raises(ConfigurationError):
        load_config(path)


def test_invalid_version_rejected(tmp_path: Path) -> None:
    text = BASE_CONFIG.replace("servo_1305 = 5.0.19", "servo_1305 = latest")
    path = _write(tmp_path, text)
    with pytest.raises(ConfigurationError):
        load_config(path)




def test_path_escape_rejected(tmp_path: Path) -> None:
    text = BASE_CONFIG.replace("log_dir = log", "log_dir = ../outside")
    path = _write(tmp_path, text)
    with pytest.raises(ConfigurationError):
        load_config(path)


def test_duplicate_item_rejected(tmp_path: Path) -> None:
    text = BASE_CONFIG.replace(
        "items = firmware,studio,servo,end_io,safe,pwr",
        "items = firmware,studio,servo,end_io,safe,pwr,servo",
    )
    path = _write(tmp_path, text)
    with pytest.raises(ConfigurationError):
        load_config(path)


def test_unknown_item_rejected(tmp_path: Path) -> None:
    text = BASE_CONFIG.replace(
        "items = firmware,studio,servo,end_io,safe,pwr",
        "items = firmware,unknown",
    )
    path = _write(tmp_path, text)
    with pytest.raises(ConfigurationError):
        load_config(path)


def test_ssh_password_must_not_be_in_ini(tmp_path: Path) -> None:
    text = BASE_CONFIG + "\n[ssh]\npassword = should-not-be-here\n"
    path = _write(tmp_path, text)
    with pytest.raises(ConfigurationError) as caught:
        load_config(path)
    assert "should-not-be-here" not in str(caught.value)


def test_ssh_optional_values_override_defaults(tmp_path: Path) -> None:
    text = BASE_CONFIG + "\n[ssh]\nport = 2222\nusername = operator\n"
    path = _write(tmp_path, text)
    config = load_config(path)
    assert config.ssh.port == 2222
    assert config.ssh.username == "operator"


def test_ssh_password_env_keys_are_no_longer_accepted(tmp_path: Path) -> None:
    """密码固定在 credentials.py；配置里连变量名都不再接受。"""
    text = BASE_CONFIG + "\n[ssh]\npassword_env = SOME_ENV\n"
    path = _write(tmp_path, text)
    with pytest.raises(ConfigurationError):
        load_config(path)


def test_unknown_version_key_rejected(tmp_path: Path) -> None:
    text = BASE_CONFIG + "bogus_version = 1.2.3\n"
    path = _write(tmp_path, text)
    with pytest.raises(ConfigurationError):
        load_config(path)


def test_missing_config_file_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        load_config(tmp_path / "missing.ini")


def test_default_section_rejected(tmp_path: Path) -> None:
    text = "[DEFAULT]\nfoo = bar\n" + BASE_CONFIG
    path = _write(tmp_path, text)
    with pytest.raises(ConfigurationError):
        load_config(path)


def test_inline_text_config_resolves_paths_against_project_root(tmp_path: Path) -> None:
    config = load_config_text(BASE_CONFIG, source=tmp_path / "script.py", project_root=tmp_path)

    assert config.root == tmp_path.resolve()
    assert config.config_path == tmp_path / "script.py"
    assert config.common.ip_file == (tmp_path / "ips.txt").resolve()
    assert config.paths.package_root == (tmp_path / "packages").resolve()


def test_inline_text_config_rejects_missing_sections() -> None:
    with pytest.raises(ConfigurationError, match="missing required configuration sections"):
        load_config_text("[common]\nip_file = ips.txt\n")


def test_inline_text_config_rejects_malformed_text() -> None:
    with pytest.raises(ConfigurationError, match="cannot parse inline configuration"):
        load_config_text("not an ini file")


def test_inline_text_config_rejects_unknown_key() -> None:
    text = BASE_CONFIG.replace("retry = 1", "retry = 1\nsurprise = yes")
    with pytest.raises(ConfigurationError, match="unknown keys"):
        load_config_text(text)
