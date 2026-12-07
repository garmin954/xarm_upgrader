"""``scripts/hardware_command_interrupt.py`` 的单元测试。

用内存假传输验证 H27 注入包装与异常归类；真机结果记录在
``docs/HARDWARE_TESTS.md §3.31``。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.exceptions import RemoteCommandError

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_command_interrupt.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_command_interrupt", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_command_interrupt"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


class FakeInner:
    def __init__(self, *, error: BaseException | None = None) -> None:
        self.error = error
        self.commands: list[tuple[str, float, bool]] = []
        self.closed = False

    def execute(self, command: str, *, timeout_s: float, sudo: bool = False) -> Any:
        self.commands.append((command, timeout_s, sudo))
        if self.error is not None:
            raise self.error
        return object()

    def close(self) -> None:
        self.closed = True


class FakeSession:
    def __init__(self, error: BaseException) -> None:
        self.error = error
        self.commands: list[tuple[str, float]] = []

    def execute_command(self, command: str, *, timeout_s: float) -> Any:
        self.commands.append((command, timeout_s))
        raise self.error


def test_classify_accepts_timeout_remote_command_error(script: ModuleType) -> None:
    outcome = script.classify(
        RemoteCommandError("remote command timed out after 1s", stage="ssh"),
        elapsed_s=1.02,
        drop_fired=False,
    )

    assert outcome["determinable"] is True
    assert outcome["timed_out"] is True
    assert outcome["stable_remote_command_error"] is True
    assert outcome["error_code"] == ErrorCode.REMOTE_COMMAND_FAILED.value


def test_classify_accepts_read_failure_after_drop(script: ModuleType) -> None:
    outcome = script.classify(
        RemoteCommandError("cannot read remote output: connection lost", stage="ssh"),
        elapsed_s=0.6,
        drop_fired=True,
    )

    assert outcome["determinable"] is True
    assert outcome["drop_fired"] is True


def test_classify_rejects_raw_exception(script: ModuleType) -> None:
    outcome = script.classify(RuntimeError("boom"), elapsed_s=0.1, drop_fired=False)

    assert outcome["determinable"] is False
    assert outcome["stable_remote_command_error"] is False


def test_transport_delegates_and_records(script: ModuleType) -> None:
    inner = FakeInner()
    transport = script.CommandInterruptingTransport(inner)

    transport.execute("uname -m", timeout_s=2.0)

    assert inner.commands == [("uname -m", 2.0, False)]
    assert transport.commands == ["uname -m"]


def test_transport_propagates_remote_command_error(script: ModuleType) -> None:
    error = RemoteCommandError("remote command timed out after 1s", stage="ssh")
    inner = FakeInner(error=error)
    transport = script.CommandInterruptingTransport(inner)

    with pytest.raises(RemoteCommandError):
        transport.execute("sleep 30", timeout_s=1.0)


def test_drop_closes_inner_and_sets_flag(script: ModuleType) -> None:
    inner = FakeInner()
    transport = script.CommandInterruptingTransport(inner)

    transport._drop()

    assert transport.drop_fired is True
    assert inner.closed is True


def test_report_requires_both_cases_and_reachability(script: ModuleType) -> None:
    cases = [
        {
            "case": "timeout",
            "determinable": True,
            "timed_out": True,
            "drop_fired": False,
        },
        {
            "case": "drop",
            "determinable": True,
            "timed_out": False,
            "drop_fired": True,
        },
    ]
    reachable = {"connected": True, "architecture": "aarch64"}

    report = script._report(
        "192.168.1.76",
        type("Config", (), {"config_path": "x"})(),
        [],
        cases,
        reachable,
    )

    assert report["checks"]["succeeded"] is True
    assert report["writes_performed"] is False


def test_main_requires_explicit_authorisation() -> None:
    module = _load_script()

    assert module.main(["--ip", "192.168.1.76"]) == 2
