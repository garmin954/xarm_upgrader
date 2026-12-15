"""CLI behavior without a real device."""

from __future__ import annotations

from pathlib import Path

import pytest

from xarm_upgrader import __version__
from xarm_upgrader.cli import main
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.upgrader import XarmUpgrader


def test_help_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["--help"])
    assert caught.value.code == 0
    assert "usage:" in capsys.readouterr().out


def test_version_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["--version"])
    assert caught.value.code == 0
    assert __version__ in capsys.readouterr().out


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


@pytest.mark.parametrize(
    "removed_flag",
    ["--allow-arm-model", "--allow-preflight-co0"],
)
def test_removed_override_flags_are_rejected(
    removed_flag: str,
    config_file: Path,
) -> None:
    """安全例外只能通过配置文件开启，CLI 不再接受临时开关。"""
    with pytest.raises(SystemExit) as caught:
        main(["--config", str(config_file), removed_flag])
    assert caught.value.code == 2


def test_reboot_requires_explicit_targets(config_file: Path) -> None:
    """只写 --reboot 不得隐式重启默认 IP 文件。"""
    assert main(["--config", str(config_file), "--reboot"]) == 2


def test_reboot_and_check_are_mutually_exclusive(config_file: Path) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["--config", str(config_file), "--reboot", "--check"])
    assert caught.value.code == 2


def test_unlock_requires_explicit_targets(config_file: Path) -> None:
    assert main(["--config", str(config_file), "--unlock"]) == 2


def test_unlock_and_reboot_are_mutually_exclusive(config_file: Path) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["--config", str(config_file), "--unlock", "--reboot"])
    assert caught.value.code == 2


def test_unlock_prompts_and_removes_only_after_remove(
    config_file: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xarm_upgrader.application.unlock_command import (
        DeviceUnlockResult,
        UnlockCommandResult,
    )
    from xarm_upgrader.domain.models.lock import LockRecord, LockState

    record = LockRecord(pid=1, started_at="t", client_id="c", task_id="task")
    seen: list[dict[str, object]] = []

    def fake_unlock(
        self: XarmUpgrader,
        ips: object = None,
        *,
        confirm: object = None,
        cancellation: object = None,
    ) -> UnlockCommandResult:
        del ips, cancellation
        seen.append({"ips": self.ips, "config": self.config, "confirm": confirm})
        assert callable(confirm)
        removed = bool(confirm(record))
        return UnlockCommandResult(
            devices=(
                DeviceUnlockResult(
                    ip="192.168.1.101",
                    lock_state=LockState.STALE,
                    record=record,
                    removed=removed,
                    requires_confirmation=not removed,
                    message=(
                        "removed stale device lock" if removed else "removal was not confirmed"
                    ),
                ),
            )
        )

    def fake_input(prompt: str) -> str:
        print(prompt, end="")
        return "remove"

    monkeypatch.setattr(XarmUpgrader, "unlock", fake_unlock)
    monkeypatch.setattr("builtins.input", fake_input)
    code = main(["--config", str(config_file), "--ip", "192.168.1.101", "--unlock"])

    assert code == 0
    output = capsys.readouterr().out
    assert "Type 'remove' to delete this stale lock" in output
    assert "Unlock result: 1/1 controller(s) clear" in output
    assert "192.168.1.101: REMOVED" in output
    assert seen[0]["ips"] == ("192.168.1.101",)
    assert seen[0]["config"] is not None
    assert callable(seen[0]["confirm"])


def test_unlock_declined_confirmation_returns_one(
    config_file: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xarm_upgrader.application.unlock_command import (
        DeviceUnlockResult,
        UnlockCommandResult,
    )
    from xarm_upgrader.domain.models.lock import LockRecord, LockState

    record = LockRecord(pid=1, started_at="t", client_id="c", task_id="task")
    monkeypatch.setattr(
        XarmUpgrader,
        "unlock",
        lambda self, *args, **kwargs: UnlockCommandResult(
            devices=(
                DeviceUnlockResult(
                    ip="192.168.1.101",
                    lock_state=LockState.STALE,
                    record=record,
                    requires_confirmation=True,
                    message="removal was not confirmed",
                ),
            )
        ),
    )
    monkeypatch.setattr("builtins.input", lambda _prompt: "")

    assert main(["--config", str(config_file), "--ip", "192.168.1.101", "--unlock"]) == 1
    output = capsys.readouterr().out
    assert "192.168.1.101: STALE" in output
    assert "removal was not confirmed" in output


def test_reboot_calls_the_api_and_reports_ready(
    config_file: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xarm_upgrader.application.reboot_command import (
        DeviceRebootResult,
        RebootCommandResult,
    )

    seen: list[dict[str, object]] = []

    def fake_reboot(
        self: XarmUpgrader,
        ips: object = None,
        *,
        cancellation: object = None,
    ) -> RebootCommandResult:
        del ips, cancellation
        seen.append({"ips": self.ips})
        return RebootCommandResult(
            devices=(
                DeviceRebootResult(
                    ip="192.168.1.101",
                    attempted=True,
                    ready=True,
                    waited_s=12.5,
                ),
            )
        )

    monkeypatch.setattr(XarmUpgrader, "reboot", fake_reboot)
    code = main(["--config", str(config_file), "--ip", "192.168.1.101", "--reboot"])

    assert code == 0
    output = capsys.readouterr().out
    assert "Reboot result: 1/1 controller(s) reachable" in output
    assert "192.168.1.101: READY (12.5s)" in output
    assert seen[0]["ips"] == ("192.168.1.101",)


def test_reboot_returns_one_when_not_ready(
    config_file: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xarm_upgrader.application.reboot_command import (
        DeviceRebootResult,
        RebootCommandResult,
    )

    monkeypatch.setattr(
        XarmUpgrader,
        "reboot",
        lambda self, *args, **kwargs: RebootCommandResult(
            devices=(
                DeviceRebootResult(
                    ip="192.168.1.101",
                    attempted=True,
                    ready=False,
                    waited_s=30.0,
                    message="device did not become reachable",
                ),
            )
        ),
    )

    assert main(["--config", str(config_file), "--ip", "192.168.1.101", "--reboot"]) == 1
    output = capsys.readouterr().out
    assert "192.168.1.101: NOT READY (30.0s)" in output
    assert "device did not become reachable" in output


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

    seen: list[tuple[tuple[str, ...], AppConfig]] = []

    def fake_run(
        self: XarmUpgrader,
        ips: object = None,
        *,
        cancellation: object = None,
    ) -> BatchResult:
        del ips, cancellation
        seen.append((self.ips, self.config))
        return BatchResult(
            devices=(DeviceUpgradeResult(ip="192.168.1.101", state=DeviceState.SUCCESS),)
        )

    monkeypatch.setattr(XarmUpgrader, "run", fake_run)
    assert main(["--config", str(config_file)]) == 0
    output = capsys.readouterr().out
    assert "1/1 device(s) successful" in output
    assert "192.168.1.101: SUCCESS" in output
    assert seen[0][0] == ("192.168.1.101",)
    assert seen[0][1].config_path == config_file.resolve()
    log_dir = config_file.parent / "log"
    assert list(log_dir.glob("batch_*_summary.log"))


def test_run_returns_one_when_a_device_failed(
    config_file: Path,
    resource_tree: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xarm_upgrader.domain.enums.states import DeviceState
    from xarm_upgrader.domain.models.results import BatchResult, DeviceUpgradeResult

    del resource_tree

    def fake_run(
        self: XarmUpgrader,
        ips: object = None,
        *,
        cancellation: object = None,
    ) -> BatchResult:
        del self, ips, cancellation
        return BatchResult(
            devices=(
                DeviceUpgradeResult(
                    ip="192.168.1.101",
                    state=DeviceState.FAILED,
                    message="flash failed",
                ),
            )
        )

    monkeypatch.setattr(XarmUpgrader, "run", fake_run)
    assert main(["--config", str(config_file), "--ip", "192.168.1.101"]) == 1
    assert "192.168.1.101: FAILED" in capsys.readouterr().out


def test_failure_summary_is_split_into_device_module_and_reason(
    config_file: Path,
    resource_tree: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """失败结果按设备、模块、原因分层输出，避免把长原因塞进设备行。"""
    from xarm_upgrader.domain.enums.errors import ErrorCode
    from xarm_upgrader.domain.enums.modules import UpgradeItemType
    from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
    from xarm_upgrader.domain.models.results import (
        BatchResult,
        DeviceUpgradeResult,
        ModuleResult,
    )
    from xarm_upgrader.domain.models.version import Version

    del resource_tree

    def fake_run(
        self: XarmUpgrader,
        ips: object = None,
        *,
        cancellation: object = None,
    ) -> BatchResult:
        del self, ips, cancellation
        return BatchResult(
            devices=(
                DeviceUpgradeResult(
                    ip="192.168.1.76",
                    state=DeviceState.FAILED,
                    modules=(
                        ModuleResult(
                            item=UpgradeItemType.SERVO,
                            state=ModuleState.FAILED,
                            current_version=Version.parse("5.0.19"),
                            target_version=Version.parse("5.0.18"),
                            error_code=ErrorCode.DEVICE_NOT_DISABLED,
                        ),
                        ModuleResult(
                            item=UpgradeItemType.END_IO,
                            state=ModuleState.PENDING,
                            current_version=Version.parse("3.1.7"),
                            target_version=Version.parse("3.1.6"),
                        ),
                    ),
                    error_code=ErrorCode.DEVICE_NOT_DISABLED,
                    message=(
                        "joint motors are enabled on axes [1, 2, 3]; "
                        "the production procedure requires the arm to be disabled"
                    ),
                ),
            )
        )

    monkeypatch.setattr(XarmUpgrader, "run", fake_run)
    assert main(["--config", str(config_file), "--ip", "192.168.1.76"]) == 1

    output = capsys.readouterr().out
    assert "Batch result: 0/1 device(s) successful" in output
    assert "192.168.1.76: FAILED" in output
    # 版本列按固定宽度对齐，箭头前会补空格；这里同时验证箭头两侧的版本。
    assert "5.0.19  -> 5.0.18" in output
    assert "[DEVICE_NOT_DISABLED]" in output
    assert "reason: joint motors are enabled on axes [1, 2, 3]" in output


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

    def fake_run(
        self: XarmUpgrader,
        ips: object = None,
        *,
        cancellation: object = None,
    ) -> BatchResult:
        del self, ips
        assert cancellation is not None
        signal.raise_signal(signal.SIGINT)
        seen.append(cancellation.is_cancelled)
        return BatchResult(
            devices=(DeviceUpgradeResult(ip="192.168.1.101", state=DeviceState.STOPPED),),
            cancelled=True,
        )

    monkeypatch.setattr(XarmUpgrader, "run", fake_run)

    assert main(["--config", str(config_file), "--ip", "192.168.1.101"]) == 1

    assert seen == [True]
    assert signal.getsignal(signal.SIGINT) is previous, "处理器必须恢复"
    captured = capsys.readouterr()
    assert "cancelled by the operator" in captured.out
    assert "STOPPED" in captured.out
    # 按下 Ctrl+C 时立即提示；不能等下一个日志事件才让操作员看到。
    assert "Ctrl+C" in captured.err
    assert "next safe boundary" in captured.err
    # 同一条提示也必须进入本次批次汇总日志，供事后审计。
    summaries = list((config_file.parent / "log").glob("batch_*_summary.log"))
    assert len(summaries) == 1
    log_text = summaries[0].read_text(encoding="utf-8")
    assert "[Ctrl+C] Cancellation requested" in log_text
    assert "next safe boundary" in log_text
