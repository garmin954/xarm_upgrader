"""目标策略单元测试：优先级、默认文件、CLI 检查与显式目标约束。"""

from __future__ import annotations

from pathlib import Path

import pytest

from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.config.targets import TargetPolicy, TargetSet
from xarm_upgrader.domain.exceptions import ConfigurationError


def test_held_targets_priority_fallback_and_add(app_config: AppConfig, tmp_path: Path) -> None:
    ip_file = tmp_path / "targets.txt"
    ip_file.write_text("192.168.1.40\n192.168.1.41\n", encoding="utf-8")

    held = TargetSet(
        app_config,
        ips=["192.168.1.10", " 192.168.1.10 "],
        ip_file=ip_file,
    )

    assert held.ips == ("192.168.1.10",)
    assert held.ip_file == ip_file.resolve()

    held.add("192.168.1.11")
    held.add("192.168.1.11")
    assert held.ips == ("192.168.1.10", "192.168.1.11")
    assert held.select("192.168.1.12") == ("192.168.1.12",)
    assert held.select([]) == held.ips
    assert held.select("") == held.ips

    with pytest.raises(ConfigurationError):
        held.add("not-an-ip")


def test_held_targets_use_ip_file_when_ips_absent(app_config: AppConfig, tmp_path: Path) -> None:
    ip_file = tmp_path / "targets.txt"
    ip_file.write_text("# comment\n192.168.1.40\n", encoding="utf-8")

    held = TargetSet(app_config, ip_file="targets.txt")

    assert held.ips == ("192.168.1.40",)
    assert held.select() == ("192.168.1.40",)


def test_held_targets_report_empty_file_and_missing_targets(
    app_config: AppConfig,
    tmp_path: Path,
) -> None:
    empty_file = tmp_path / "empty.txt"
    empty_file.write_text("# empty\n", encoding="utf-8")

    with pytest.raises(ConfigurationError, match="no target IP addresses were found"):
        TargetSet(app_config, ip_file=empty_file).select()

    with pytest.raises(ConfigurationError, match="no target IPs configured"):
        TargetSet(app_config).select()


def test_cli_upgrade_sources_precedence(app_config: AppConfig) -> None:
    policy = TargetPolicy(app_config)

    assert policy.cli_upgrade_sources("192.168.1.20", "targets.txt") == (
        ("192.168.1.20",),
        "targets.txt",
    )
    assert policy.cli_upgrade_sources(None, "targets.txt") == (None, "targets.txt")
    assert policy.cli_upgrade_sources(None, None) == (None, app_config.common.ip_file)
    assert policy.cli_upgrade_sources("", None) == (None, None)


def test_cli_requires_explicit_targets_for_reboot_and_unlock(app_config: AppConfig) -> None:
    policy = TargetPolicy(app_config)

    with pytest.raises(ConfigurationError, match="--reboot requires --ip or --ip-file"):
        policy.require_explicit_cli_targets(None, None, command="reboot")
    with pytest.raises(ConfigurationError, match="--unlock requires --ip or --ip-file"):
        policy.require_explicit_cli_targets(None, None, command="unlock")

    policy.require_explicit_cli_targets("192.168.1.20", None, command="reboot")
    policy.require_explicit_cli_targets(None, "targets.txt", command="unlock")


def test_check_reports_explicit_ip_and_ignored_file(app_config: AppConfig) -> None:
    check = TargetPolicy(app_config).check("192.168.1.20", "ignored.txt")

    assert check.status == "192.168.1.20 (from --ip)"
    assert check.warnings == ("--ip was provided; --ip-file is ignored",)


def test_check_reports_ip_file_and_default_file(app_config: AppConfig, tmp_path: Path) -> None:
    policy = TargetPolicy(app_config)
    ip_file = tmp_path / "targets.txt"
    ip_file.write_text("192.168.1.20\n192.168.1.21\n", encoding="utf-8")

    explicit = policy.check(None, "targets.txt")
    assert explicit.status == f"2 address(es) from {ip_file.resolve()}"
    assert explicit.warnings == ()

    empty = tmp_path / "empty.txt"
    empty.write_text("# empty\n", encoding="utf-8")
    empty_check = policy.check(None, empty)
    assert empty_check.status == f"0 address(es) from {empty.resolve()}"
    assert empty_check.warnings == (f"IP file contains no active addresses: {empty.resolve()}",)

    default_path = app_config.common.ip_file
    missing = policy.check(None, None)
    assert missing.status == f"not checked (missing {default_path})"
    assert missing.warnings == (f"default IP file does not exist: {default_path}",)

    default_path.write_text("192.168.1.30\n", encoding="utf-8")
    present = policy.check(None, None)
    assert present.status == f"1 address(es) from {default_path}"
    assert present.warnings == ()
