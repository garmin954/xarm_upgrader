"""``scripts/hardware_lock_smoke.py`` 的单元测试。

用内存假设备验证锁编排与安全前置。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from xarm_upgrader.config.loader import load_config
from xarm_upgrader.devices.lock import LockRecord

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_lock_smoke.py"
IP = "192.168.1.76"
LOCK_PATH = "/run/xarm_upgrade.lock"
STARTED_AT = "2026-12-04T00:00:00+00:00"
PID = 4321


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_lock_smoke", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_lock_smoke"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


class FakeRemote:
    """用内存字典模拟设备文件系统与命令执行。"""

    def __init__(
        self,
        files: dict[str, str] | None = None,
        *,
        alive: Any | None = None,
    ) -> None:
        self.files = dict(files or {})
        self.alive = alive or (lambda pid: pid == PID)
        self.rm_calls: list[str] = []
        self.mv_calls: list[tuple[str, str]] = []

    def run(self, command: str, sudo: bool = False) -> str:
        del sudo
        if command.startswith("test -f "):
            path = command[len("test -f ") :].split(" &&", 1)[0]
            return "present\n" if path in self.files else "absent\n"
        if command.startswith("cat "):
            path = command.split(" ", 1)[1]
            return self.files[path]
        if command.startswith("if (set -C; cat "):
            head = command[len("if (set -C; cat ") :]
            source, rest = head.split(" > ", 1)
            target = rest.split(")", 1)[0]
            staging = command.rsplit("rm -f ", 1)[1]
            if target in self.files:
                outcome = "exists\n"
            elif source in self.files:
                self.files[target] = self.files.pop(source)
                outcome = "created\n"
            else:
                outcome = "failed\n"
            self.files.pop(staging, None)
            return outcome
        if command.startswith("mv "):
            _, source, target = command.split()
            self.files[target] = self.files.pop(source)
            self.mv_calls.append((source, target))
            return ""
        if command.startswith("rm -f "):
            path = command[len("rm -f ") :]
            self.files.pop(path, None)
            self.rm_calls.append(path)
            return ""
        raise AssertionError(f"unexpected remote command: {command!r}")

    def write_text(self, remote: str, payload: str) -> None:
        self.files[remote] = payload

    def is_pid_alive(self, pid: int) -> bool:
        return bool(self.alive(pid))


def _ops(script: ModuleType, remote: FakeRemote) -> Any:
    return script.LockOps(
        path=LOCK_PATH,
        run=remote.run,
        write_text=remote.write_text,
        is_pid_alive=remote.is_pid_alive,
    )


def test_run_checks_covers_all_lock_states(script: ModuleType) -> None:
    remote = FakeRemote()
    steps = script.run_checks(
        _ops(script, remote),
        client_id="h6-test",
        task_id="h6-task",
        pid=PID,
        started_at=STARTED_AT,
    )

    assert all(step.ok for step in steps), [step.as_dict() for step in steps if not step.ok]
    assert [step.name for step in steps] == [
        "initial-lock-absent",
        "acquire-and-held",
        "staging-moved",
        "same-client-conflict",
        "foreign-conflict",
        "lock-unchanged-after-conflicts",
        "release",
        "stale-detected",
        "stale-not-auto-removed",
        "stale-manual-cleanup",
        "foreign-detected",
        "foreign-not-auto-removed",
        "foreign-manual-cleanup",
        "unreadable-detected",
        "unreadable-not-auto-removed",
        "unreadable-manual-cleanup",
        "final-lock-absent",
    ]
    assert remote.files == {}
    # release + 三次人工清理
    assert len(remote.rm_calls) == 4


def test_run_checks_aborts_on_a_foreign_lock_without_touching_it(
    script: ModuleType,
) -> None:
    record = LockRecord(
        pid=PID,
        started_at=STARTED_AT,
        client_id="someone-else",
        task_id="other-task",
    )
    remote = FakeRemote({LOCK_PATH: record.to_json()})

    steps = script.run_checks(
        _ops(script, remote),
        client_id="h6-test",
        task_id="h6-task",
        pid=PID,
        started_at=STARTED_AT,
    )

    assert len(steps) == 1
    assert steps[0].name == "initial-lock-absent"
    assert steps[0].ok is False
    assert steps[0].detail == "foreign"
    assert remote.files[LOCK_PATH] == record.to_json()
    assert remote.rm_calls == []
    assert remote.mv_calls == []


def test_stale_is_reported_and_not_deleted_before_manual_cleanup(
    script: ModuleType,
) -> None:
    remote = FakeRemote()
    steps = script.run_checks(
        _ops(script, remote),
        client_id="h6-test",
        task_id="h6-task",
        pid=PID,
        started_at=STARTED_AT,
    )

    stale_step = next(step for step in steps if step.name == "stale-not-auto-removed")
    assert stale_step.ok is True
    assert stale_step.detail == "DEVICE_BUSY"


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def connect(self, timeout_s: float) -> None:
        del timeout_s
        self.calls.append("connect")

    def close(self) -> None:
        self.calls.append("close")

    def execute_command(self, *args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("proxy checks must use injected LockOps")

    def upload_file(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs
        raise AssertionError("proxy checks must use injected LockOps")


class FakeFactory:
    def __init__(self, session: FakeSession) -> None:
        self._session = session
        self.opened: list[str] = []

    def open(self, ip: str, *, config: Any) -> FakeSession:
        del config
        self.opened.append(ip)
        return self._session


def _probe(script: ModuleType, session: FakeSession, remote: FakeRemote, config: Any) -> Any:
    ops = _ops(script, remote)
    return script.probe(
        IP,
        config,
        session_factory=FakeFactory(session),
        ops_factory=lambda unused: ops,
        client_id="h6-test",
        task_id="h6-task",
        pid=PID,
        started_at=STARTED_AT,
    )


def test_probe_connects_runs_checks_and_closes(
    script: ModuleType,
    app_config: Any,
) -> None:
    session = FakeSession()
    remote = FakeRemote()

    report = _probe(script, session, remote, app_config)

    assert session.calls == ["connect", "close"]
    assert report["writes_performed"] is True
    assert report["final_lock_present"] is False
    assert script.exit_code(report) == 0


def test_probe_leaves_a_pre_existing_lock_in_place(
    script: ModuleType,
    app_config: Any,
) -> None:
    session = FakeSession()
    record = LockRecord(
        pid=PID,
        started_at=STARTED_AT,
        client_id="someone-else",
        task_id="other-task",
    )
    remote = FakeRemote({LOCK_PATH: record.to_json()})

    report = _probe(script, session, remote, app_config)

    assert report["final_lock_present"] is True
    assert remote.files[LOCK_PATH] == record.to_json()
    assert script.exit_code(report) == 1


def test_main_refuses_to_write_without_the_explicit_flag(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_factory() -> Any:
        raise AssertionError("factory must not be called before the flag check")

    monkeypatch.setattr(script, "XArmControllerFactory", fail_factory)

    assert script.main(["--ip", IP]) == 2
    assert "--allow-lock-write" in capsys.readouterr().err


def test_main_wires_the_script_with_the_flag(
    script: ModuleType,
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession()
    ops = _ops(script, FakeRemote(alive=lambda pid: pid != 999_999))
    monkeypatch.setattr(script, "XArmControllerFactory", lambda: FakeFactory(session))

    def from_session(
        cls: type[Any],
        current: Any,
        *,
        lock_path: str,
        timeout_s: float,
    ) -> Any:
        del cls, current, lock_path, timeout_s
        return ops

    monkeypatch.setattr(script.LockOps, "from_session", classmethod(from_session))
    config = load_config(config_file)
    monkeypatch.setattr(script, "_load_config", lambda: config)

    assert (
        script.main(
            [
                "--ip",
                IP,
                "--allow-lock-write",
            ]
        )
        == 0
    )
    assert session.calls == ["connect", "close"]


def test_exit_code_maps_dependency_errors_to_two(script: ModuleType) -> None:
    report = {
        "steps": [
            {
                "name": "probe",
                "ok": False,
                "detail": None,
                "error": {"code": "ModuleNotFoundError", "message": "missing"},
            }
        ]
    }

    assert script.exit_code(report) == 2
