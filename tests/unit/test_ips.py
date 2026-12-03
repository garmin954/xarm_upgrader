"""IP file and target selection tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from xarm_upgrader.config.ips import (
    normalize_ip,
    parse_ip_file,
    select_target_ips,
)
from xarm_upgrader.domain.exceptions import ConfigurationError


def test_normalize_ipv4_only() -> None:
    assert normalize_ip(" 192.168.1.10 ") == "192.168.1.10"
    with pytest.raises(ConfigurationError):
        normalize_ip("::1")
    with pytest.raises(ConfigurationError):
        normalize_ip("not-an-ip")


def test_parse_comments_blank_lines_and_dedupe(tmp_path: Path) -> None:
    path = tmp_path / "ips.txt"
    path.write_text(
        "# comment\n\n192.168.1.10\n192.168.1.11\n192.168.1.10\n",
        encoding="utf-8",
    )
    assert parse_ip_file(path) == ("192.168.1.10", "192.168.1.11")


def test_empty_file_returns_empty_tuple(tmp_path: Path) -> None:
    path = tmp_path / "ips.txt"
    path.write_text("# nothing\n\n", encoding="utf-8")
    assert parse_ip_file(path) == ()


def test_invalid_line_fails_with_line_number(tmp_path: Path) -> None:
    path = tmp_path / "ips.txt"
    path.write_text("192.168.1.10\nbad-ip\n", encoding="utf-8")
    with pytest.raises(ConfigurationError) as caught:
        parse_ip_file(path)
    assert "line 2" in str(caught.value)


def test_missing_file_fails(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        parse_ip_file(tmp_path / "missing.txt")


def test_explicit_ip_wins_over_file(tmp_path: Path) -> None:
    path = tmp_path / "ips.txt"
    path.write_text("10.0.0.1\n", encoding="utf-8")
    assert select_target_ips(["10.0.0.2"], path) == ("10.0.0.2",)


def test_no_explicit_ip_reads_file(tmp_path: Path) -> None:
    path = tmp_path / "ips.txt"
    path.write_text("10.0.0.1\n", encoding="utf-8")
    assert select_target_ips(None, path) == ("10.0.0.1",)


def test_empty_explicit_list_is_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        select_target_ips([], tmp_path / "unused.txt")
