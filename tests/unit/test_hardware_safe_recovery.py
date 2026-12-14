"""``scripts/hardware_safe_recovery.py`` 的单元测试。

只验证不接触设备的授权门禁、参数校验和报告字段；真实烧写必须由操作员
在真机上执行，测试不连接设备、不写文件。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from xarm_upgrader.config.loader import load_config

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_safe_recovery.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_safe_recovery", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_safe_recovery"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


def _write_config(directory: Path, target: str = "5.6.15") -> Path:
    """写一份最小恢复配置；绝对路径会让项目根目录指向该临时目录。"""
    path = directory / "safe_recovery.ini"
    path.write_text(
        "\n".join(
            [
                "[common]",
                "ip_file = ips.txt",
                "items = safe",
                "reboot_wait_s = 180",
                "connect_timeout_s = 10",
                "command_timeout_s = 180",
                "retry = 1",
                "flash_retry = 0",
                "log_dir = log",
                "",
                "[Paths]",
                "package_root = packages",
                "flash_tool_dir = tools",
                "",
                "[Versions]",
                f"safe_mini = {target}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path


def test_parser_defaults(script: ModuleType) -> None:
    args = script.build_parser().parse_args([])

    assert args.ip == "192.168.1.76"
    assert not hasattr(args, "config")
    assert args.preview_only is False
    assert args.allow_safe_recovery_write is False
    assert args.ack_preflight_bypass is False


def test_main_refuses_write_without_allow_flag(
    script: ModuleType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = script.main(["--confirm-version", "5.6.15", "--ack-preflight-bypass"])

    assert code == 2
    assert "--allow-safe-recovery-write" in capsys.readouterr().err


def test_main_refuses_write_without_preflight_bypass(
    script: ModuleType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = script.main(["--confirm-version", "5.6.15", "--allow-safe-recovery-write"])

    assert code == 2
    assert "--ack-preflight-bypass" in capsys.readouterr().err


def test_main_refuses_write_without_confirm_version(
    script: ModuleType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = script.main(["--allow-safe-recovery-write", "--ack-preflight-bypass"])

    assert code == 2
    assert "--confirm-version" in capsys.readouterr().err


def test_main_rejects_confirm_version_mismatch(
    script: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = load_config(_write_config(tmp_path))
    monkeypatch.setattr(script, "_load_config", lambda: config)

    code = script.main(
        [
            "--confirm-version",
            "5.6.14",
            "--allow-safe-recovery-write",
            "--ack-preflight-bypass",
        ]
    )

    assert code == 2
    assert "does not match" in capsys.readouterr().err


def test_report_marks_writes_only_after_flash(
    script: ModuleType,
    tmp_path: Path,
) -> None:
    config = load_config(_write_config(tmp_path))

    preview = script._report(
        "192.168.1.76",
        config,
        preview_only=True,
        steps=[],
        flash=None,
        reboot=None,
        exit_code=0,
    )
    written = script._report(
        "192.168.1.76",
        config,
        preview_only=False,
        steps=[],
        flash={"succeeded": True},
        reboot=None,
        exit_code=0,
    )

    assert preview["mode"] == "preview"
    assert preview["writes_performed"] is False
    assert written["mode"] == "safe-recovery-write"
    assert written["writes_performed"] is True
    assert any("board 10" in note for note in written["notes"])
