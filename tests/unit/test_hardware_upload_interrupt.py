"""``scripts/hardware_upload_interrupt.py`` 的单元测试。

用内存假传输验证 H26 注入边界：上传中途抛错、后续命令被阻断、安装
报告判定。真机结果记录在 ``docs/HARDWARE_TESTS.md §3.30``。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from xarm_upgrader.domain.exceptions import RemoteCommandError, TransferError
from xarm_upgrader.domain.models.commands import RemoteCommandResult

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_upload_interrupt.py"
TARGET = "/home/uf/xArm/tmp-h26-upload-interrupt"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_upload_interrupt", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_upload_interrupt"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


class FakeInner:
    def __init__(self, total: int = 100, step: int = 25) -> None:
        self.total = total
        self.step = step
        self.upload_calls = 0
        self.executed: list[str] = []
        self.closed = False

    def upload(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
        progress_callback: Any | None = None,
    ) -> None:
        del local_path, remote_path, timeout_s
        self.upload_calls += 1
        if progress_callback is None:
            return
        for sent in range(0, self.total + 1, self.step):
            progress_callback(sent, self.total)

    def execute(self, command: str, *, timeout_s: float, sudo: bool = False) -> Any:
        del timeout_s, sudo
        self.executed.append(command)
        return RemoteCommandResult(0, stdout="ok\n")

    def close(self) -> None:
        self.closed = True


class SilentInner(FakeInner):
    """模拟回调从未触发（上传完成）。"""

    def upload(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs
        self.upload_calls += 1


def _transport(script: ModuleType, inner: Any, *, fraction: float = 0.5) -> Any:
    return script.InterruptingTransport(
        inner,
        abort_fraction=fraction,
        target_remote_path=TARGET,
    )


def test_upload_aborts_at_configured_fraction(script: ModuleType) -> None:
    inner = FakeInner(total=100, step=25)
    transport = _transport(script, inner, fraction=0.5)

    with pytest.raises(TransferError):
        transport.upload(Path("firmware.tar.gz"), TARGET, timeout_s=10.0)

    assert transport.package_upload_attempted is True
    assert transport.interrupted is True
    assert transport.package_upload_completed is False
    assert transport.sent_at_abort == 50
    assert transport.total_bytes == 100
    assert inner.closed is True


def test_commands_are_blocked_after_interruption(script: ModuleType) -> None:
    inner = FakeInner()
    transport = _transport(script, inner)
    with pytest.raises(TransferError):
        transport.upload(Path("firmware.tar.gz"), TARGET, timeout_s=10.0)

    with pytest.raises(RemoteCommandError):
        transport.execute("rm -f /tmp/x", timeout_s=10.0)

    assert inner.executed == []
    assert "rm -f /tmp/x" in transport.commands_blocked


def test_only_read_only_commands_allowed_before_interruption(script: ModuleType) -> None:
    inner = FakeInner()
    transport = _transport(script, inner)

    assert transport.execute("uname -m", timeout_s=10.0).stdout == "ok\n"
    assert inner.executed == ["uname -m"]

    with pytest.raises(RemoteCommandError):
        transport.execute("chmod a+x /home/uf/install_firmware_h26.sh", timeout_s=10.0)
    assert inner.executed == ["uname -m"]


def test_non_target_upload_is_blocked(script: ModuleType) -> None:
    inner = FakeInner()
    transport = _transport(script, inner)

    with pytest.raises(TransferError):
        transport.upload(
            Path("install_firmware.sh"),
            "/home/uf/install_firmware_h26.sh",
            timeout_s=10.0,
        )

    assert inner.upload_calls == 0
    assert "upload /home/uf/install_firmware_h26.sh" in transport.commands_blocked


def test_upload_without_callback_completes(script: ModuleType) -> None:
    inner = SilentInner()
    transport = _transport(script, inner)

    transport.upload(Path("firmware.tar.gz"), TARGET, timeout_s=10.0)

    assert transport.interrupted is False
    assert transport.package_upload_completed is True


def _good_checks(script: ModuleType) -> dict[str, bool]:
    return script.evaluate_result(
        failure_step="transfer",
        error_code="TRANSFER_FAILED",
        step_names=["check_package"],
        interrupted=True,
        upload_completed=False,
        commands_attempted=["uname -m", "rm -f /home/uf/install_firmware_h26.sh"],
        log_changed=False,
        partial_removed=True,
    )


def test_evaluate_result_accepts_expected_outcome(script: ModuleType) -> None:
    checks = _good_checks(script)

    assert checks["succeeded"] is True
    assert checks["transfer_failed"] is True
    assert checks["install_not_started"] is True
    assert checks["no_reboot"] is True


@pytest.mark.parametrize(
    "overrides",
    [
        {"failure_step": None},
        {"error_code": "FIRMWARE_INSTALL_FAILED"},
        {"interrupted": False},
        {"upload_completed": True},
        {"step_names": ["check_package", "upload_script"]},
        {"step_names": ["check_package", "run_install"]},
        {"commands_attempted": ["sudo reboot"]},
        {"log_changed": True},
        {"partial_removed": False},
    ],
)
def test_evaluate_result_rejects_each_deviation(
    script: ModuleType, overrides: dict[str, Any]
) -> None:
    args: dict[str, Any] = {
        "failure_step": "transfer",
        "error_code": "TRANSFER_FAILED",
        "step_names": ["check_package"],
        "interrupted": True,
        "upload_completed": False,
        "commands_attempted": [],
        "log_changed": False,
        "partial_removed": True,
    }
    args.update(overrides)

    assert script.evaluate_result(**args)["succeeded"] is False
