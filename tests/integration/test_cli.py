"""CLI behavior without a real device."""

from __future__ import annotations

from pathlib import Path

import pytest

from xarm_upgrader.cli import main
from xarm_upgrader.domain.enums.device import ArmModel
from xarm_upgrader.domain.models.results import BatchResult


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


def test_allow_arm_model_merges_into_config(
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_run_upgrade(**kwargs: object) -> BatchResult:
        captured.update(kwargs)
        return BatchResult(devices=(), cancelled=False)

    monkeypatch.setattr("xarm_upgrader.cli.run_upgrade", fake_run_upgrade)
    (config_file.parent / "log").mkdir(exist_ok=True)

    code = main(
        [
            "--config",
            str(config_file),
            "--ip",
            "192.168.1.76",
            "--allow-arm-model",
            "XI1305",
        ]
    )

    assert code == 0
    config = captured["config"]
    assert config.common.allow_arm_models == frozenset({ArmModel.XI1305})  # type: ignore[attr-defined]


def test_invalid_allow_arm_model_returns_2(
    config_file: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(
        [
            "--check",
            "--config",
            str(config_file),
            "--allow-arm-model",
            "XI9999",
        ]
    )

    assert code == 2
    assert "CONFIGURATION_INVALID" in capsys.readouterr().err


def test_run_reports_the_batch_result_and_exit_code(
    config_file: Path,
    resource_tree: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 5 起 CLI 真正执行批次；这里用替身批次验证输出与退出码。"""
    del resource_tree
    from xarm_upgrader.domain.enums.states import DeviceState
    from xarm_upgrader.domain.models.results import BatchResult, DeviceUpgradeResult

    class Manager:
        def run(self, request, *, cancellation=None):
            del request, cancellation
            return BatchResult(
                devices=(DeviceUpgradeResult(ip="192.168.1.101", state=DeviceState.SUCCESS),)
            )

    monkeypatch.setattr("xarm_upgrader.api._build_batch_manager", lambda factory=None: Manager())
    assert main(["--config", str(config_file)]) == 0
    output = capsys.readouterr().out
    assert "1/1 device(s) successful" in output
    assert "192.168.1.101: SUCCESS" in output
    assert (config_file.parent / "log" / "upgrade.log").exists()


def test_allow_preflight_co0_flag_enables_the_controlled_assist(
    config_file: Path,
    resource_tree: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del resource_tree, capsys
    from xarm_upgrader.domain.enums.states import DeviceState
    from xarm_upgrader.domain.models.results import BatchResult, DeviceUpgradeResult

    seen: list[bool] = []

    class Manager:
        def run(self, request, *, cancellation=None):
            del cancellation
            seen.append(request.config.common.preflight_co0)
            return BatchResult(
                devices=(DeviceUpgradeResult(ip="192.168.1.101", state=DeviceState.SUCCESS),)
            )

    monkeypatch.setattr("xarm_upgrader.api._build_batch_manager", lambda factory=None: Manager())
    assert main(["--config", str(config_file), "--allow-preflight-co0"]) == 0
    assert seen == [True]


def test_run_returns_one_when_a_device_failed(
    config_file: Path,
    resource_tree: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xarm_upgrader.domain.enums.states import DeviceState
    from xarm_upgrader.domain.models.results import BatchResult, DeviceUpgradeResult

    del resource_tree

    class Manager:
        def run(self, request, *, cancellation=None):
            del request, cancellation
            return BatchResult(
                devices=(
                    DeviceUpgradeResult(
                        ip="192.168.1.101",
                        state=DeviceState.FAILED,
                        message="flash failed",
                    ),
                )
            )

    monkeypatch.setattr("xarm_upgrader.api._build_batch_manager", lambda factory=None: Manager())
    assert main(["--config", str(config_file), "--ip", "192.168.1.101"]) == 1
    assert "192.168.1.101: FAILED" in capsys.readouterr().out


def test_ctrl_c_sets_the_token_instead_of_killing_the_run(
    config_file: Path,
    resource_tree: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLI 安装 SIGINT 处理器；取消只设置令牌，由批次在安全边界停止。"""
    import signal

    from xarm_upgrader.domain.enums.states import DeviceState
    from xarm_upgrader.domain.models.results import BatchResult, DeviceUpgradeResult

    del resource_tree
    previous = signal.getsignal(signal.SIGINT)
    seen: list[bool] = []

    class Manager:
        def run(self, request, *, cancellation=None):
            del request
            signal.raise_signal(signal.SIGINT)
            seen.append(cancellation.is_cancelled)
            return BatchResult(
                devices=(DeviceUpgradeResult(ip="192.168.1.101", state=DeviceState.STOPPED),),
                cancelled=True,
            )

    monkeypatch.setattr("xarm_upgrader.api._build_batch_manager", lambda factory=None: Manager())

    assert main(["--config", str(config_file), "--ip", "192.168.1.101"]) == 1

    assert seen == [True]
    assert signal.getsignal(signal.SIGINT) is previous, "处理器必须恢复"
    output = capsys.readouterr().out
    assert "cancelled by the operator" in output
    assert "STOPPED" in output
