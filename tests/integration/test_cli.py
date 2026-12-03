"""CLI behavior without a real device."""

from __future__ import annotations

from pathlib import Path

import pytest

from xarm_upgrader.cli import main


def test_help_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["--help"])
    assert caught.value.code == 0
    assert "usage:" in capsys.readouterr().out


def test_version_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["--version"])
    assert caught.value.code == 0
    assert "0.1.0" in capsys.readouterr().out


def test_check_passes_with_local_resources(
    config_file: Path,
    resource_tree: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    del resource_tree
    assert main(["--check", "--config", str(config_file)]) == 0
    output = capsys.readouterr().out
    assert "Local resources: OK" in output
    assert "No device connection was attempted." in output
    assert "firmware -> 2.8.2" in output


def test_check_ip_takes_precedence(
    config_file: Path,
    resource_tree: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    del resource_tree
    code = main(
        [
            "--check",
            "--config",
            str(config_file),
            "--ip",
            "192.168.1.55",
            "--ip-file",
            "ignored.txt",
        ]
    )
    assert code == 0
    output = capsys.readouterr().out
    assert "192.168.1.55 (from --ip)" in output
    assert "--ip-file is ignored" in output


def test_check_invalid_ip_returns_2(
    config_file: Path,
    resource_tree: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    del resource_tree
    assert main(["--check", "--config", str(config_file), "--ip", "bad"]) == 2
    assert "CONFIGURATION_INVALID" in capsys.readouterr().err


def test_missing_config_returns_2(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--check", "--config", str(tmp_path / "missing.ini")]) == 2
    assert "CONFIGURATION_INVALID" in capsys.readouterr().err


def test_empty_default_ip_file_only_warns(
    config_file: Path,
    resource_tree: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (resource_tree / "ips.txt").write_text("# empty\n", encoding="utf-8")
    assert main(["--check", "--config", str(config_file)]) == 0
    output = capsys.readouterr().out
    assert "contains no active addresses" in output


def test_check_does_not_duplicate_resource_warnings(
    config_file: Path,
    resource_tree: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    servo_dir = resource_tree / "packages/driver/servo/xarm1305"
    (servo_dir / "ServoGD32F425App_V5.0.19_debug_second.bin").write_bytes(b"y")
    assert main(["--check", "--config", str(config_file)]) == 0
    output = capsys.readouterr().out
    assert output.count("servo candidates") == 1


def test_run_with_ip_stops_before_device_io(
    config_file: Path,
    resource_tree: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    del resource_tree
    assert main(["--config", str(config_file), "--ip", "192.168.1.101"]) == 1
    assert "NOT_IMPLEMENTED" in capsys.readouterr().err
    assert (config_file.parent / "log" / "upgrade.log").exists()
