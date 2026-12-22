"""``scripts/hardware_studio_restart.py`` 的单元测试。

用内存假设备验证顺序：脚本调用生产 ``StudioService.restart()``，
先停止 Studio，再执行已安装启动脚本，最后读取 Studio WebSocket 版本确认
恢复且版本不变；全程不重启控制器。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import (
    DeviceIdentityError,
    DeviceReadError,
    RemoteCommandError,
)
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.studio.layout import REMOTE_START_LOG, REMOTE_START_SCRIPT

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_studio_restart.py"
IP = "192.168.1.76"
STOP_NAMES = ("xarmdaemon", "xarmcore", "xarmparam", "xarm_jedi")


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_studio_restart", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_studio_restart"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


def _device() -> DeviceInfo:
    return DeviceInfo(
        ip=IP,
        arm_sn="XS130510D43A04",
        arm_model=ArmModel.XS1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=Architecture.AARCH64,
        axis_count=7,
        device_type=7,
    )


def _plan(config: Any, *, current: str = "2.8.2") -> UpgradePlan:
    target = config.target_for(UpgradeItemType.STUDIO)
    item = UpgradeItem(
        item=UpgradeItemType.STUDIO,
        target_version=target,
        current_version=Version.parse(current),
        package=Package(
            item=UpgradeItemType.STUDIO,
            version=target,
            path=Path("packages/studio/xarmstudio-aarch64-2.8.2.tar.gz"),
        ),
        state=ModuleState.SKIPPED if current == target.normalized else ModuleState.READY,
    )
    return UpgradePlan(
        device=_device(),
        items=(item,),
        versions=DeviceVersions(studio=Version.parse(current)),
        requires_reboot=False,
    )


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeSession:
    """记录远端命令；可注入启动脚本缺失、停止异常或启动失败。"""

    def __init__(
        self,
        *,
        script_present: bool = True,
        stop_raises: bool = False,
        start_exit: int = 0,
        identity: DeviceInfo | None = None,
    ) -> None:
        self._script_present = script_present
        self._stop_raises = stop_raises
        self._start_exit = start_exit
        self._identity = identity or _device()
        self._architecture = self._identity.architecture
        self.connected = False
        self.commands: list[tuple[str, bool]] = []
        self.closed = False

    def connect(self, timeout_s: float) -> None:
        del timeout_s
        self.connected = True

    def read_architecture(self) -> Architecture:
        return self._architecture

    def read_identity(self) -> DeviceInfo:
        return self._identity

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        del timeout_s
        self.commands.append((command, sudo))
        if command.startswith(f"test -f {REMOTE_START_SCRIPT}"):
            return RemoteCommandResult(
                0,
                stdout="present\n" if self._script_present else "absent\n",
            )
        if command.startswith("NAME="):
            if self._stop_raises:
                raise RemoteCommandError("stop command unavailable", stage="stop_studio")
            return RemoteCommandResult(0)
        if "nohup sh" in command:
            if self._start_exit != 0:
                return RemoteCommandResult(self._start_exit, stderr="start failed")
            return RemoteCommandResult(0, stdout="4321\n")
        return RemoteCommandResult(0)

    def close(self) -> None:
        self.closed = True


class FakeFactory:
    def __init__(self, session: FakeSession) -> None:
        self._session = session
        self.opened: list[tuple[str, Any]] = []

    def open(self, ip: str, *, config: Any) -> FakeSession:
        self.opened.append((ip, config))
        return self._session


class FakePreflight:
    def __init__(
        self,
        *,
        plan: UpgradePlan | None = None,
        error: Exception | None = None,
    ) -> None:
        self._plan = plan
        self._error = error

    def build_plan(self, session: Any, request: Any) -> UpgradePlan:
        del session, request
        if self._error is not None:
            raise self._error
        assert self._plan is not None
        return self._plan


class FakeStudioReader:
    def __init__(self, outcomes: list[Version | Exception]) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0

    def __call__(self) -> Version:
        self.calls += 1
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _run(
    script: ModuleType,
    config: Any,
    *,
    preview_only: bool = False,
    allow_studio_restart: bool = True,
    start_only: bool = False,
    session: FakeSession | None = None,
    plan: UpgradePlan | None = None,
    preflight_error: Exception | None = None,
    reader: FakeStudioReader | None = None,
    clock: FakeClock | None = None,
    start_timeout_s: float = 10.0,
    start_poll_s: float = 0.5,
) -> tuple[dict[str, Any], FakeSession, FakeStudioReader]:
    session = session or FakeSession()
    reader = reader or FakeStudioReader([Version.parse("2.8.2"), Version.parse("2.8.2")])
    active_clock = clock or FakeClock()
    report = script.execute(
        IP,
        config,
        preview_only=preview_only,
        allow_studio_restart=allow_studio_restart,
        start_only=start_only,
        factory=FakeFactory(session),
        preflight=FakePreflight(plan=plan or _plan(config), error=preflight_error),
        studio_version_reader=reader,
        clock=active_clock,
        sleep=active_clock.sleep,
        start_timeout_s=start_timeout_s,
        start_poll_s=start_poll_s,
    )
    return report, session, reader


def test_preview_only_checks_and_never_stops_or_starts(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    report, session, reader = _run(
        script,
        config,
        preview_only=True,
        allow_studio_restart=False,
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is False
    assert report["rebooted"] is False
    assert reader.calls == 0
    assert session.closed is True
    assert any(
        command.startswith(f"test -f {REMOTE_START_SCRIPT}") for command, _ in session.commands
    )
    assert not any(command.startswith("NAME=") for command, _ in session.commands)
    assert not any("nohup sh" in command for command, _ in session.commands)
    assert [step["name"] for step in report["steps"]] == [
        "validate-local",
        "preflight",
        "studio-plan",
        "start-script-precheck",
        "studio-restart-skipped",
        "close",
    ]


def test_execute_requires_allow_flag_before_any_write(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    report, session, _ = _run(script, config, allow_studio_restart=False)

    assert report["exit_code"] == 2
    assert report["writes_performed"] is False
    assert not any(command.startswith("NAME=") for command, _ in session.commands)
    assert not any("nohup sh" in command for command, _ in session.commands)


def test_stops_before_starts_and_verifies_restored_studio(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    clock = FakeClock()
    reader = FakeStudioReader(
        [
            Version.parse("2.8.2"),
            DeviceReadError("studio not accepting websocket yet", stage="versions"),
            Version.parse("2.8.2"),
        ]
    )
    report, session, reader = _run(script, config, reader=reader, clock=clock)

    assert report["exit_code"] == 0
    assert report["writes_performed"] is True
    assert report["rebooted"] is False
    assert session.closed is True
    assert reader.calls == 3

    commands = [command for command, _ in session.commands]
    script_index = next(
        index for index, command in enumerate(commands) if command.startswith("test -f ")
    )
    stop_indices = [index for index, command in enumerate(commands) if command.startswith("NAME=")]
    start_index = next(index for index, command in enumerate(commands) if "nohup sh" in command)
    assert len(stop_indices) == len(STOP_NAMES)
    assert script_index < min(stop_indices)
    assert max(stop_indices) < start_index
    for index, name in zip(stop_indices, STOP_NAMES, strict=True):
        assert commands[index].startswith(f"NAME={name};")
        assert session.commands[index][1] is True
    start_command, start_sudo = session.commands[start_index]
    assert start_sudo is True
    assert f"nohup sh {REMOTE_START_SCRIPT}" in start_command
    assert f">{REMOTE_START_LOG} 2>&1 </dev/null & echo $!" in start_command
    assert "reboot" not in start_command.lower()

    studio = report["studio"]
    assert studio["version_before"]["normalized"] == "2.8.2"
    assert studio["version_after"]["normalized"] == "2.8.2"
    assert studio["version_matched"] is True
    assert studio["start_pid"] == "4321"
    assert studio["read_attempts"] == 2
    assert studio["waited_s"] is not None and studio["waited_s"] > 0
    assert studio["stop_message"] == "stopped"
    assert studio["succeeded"] is True
    assert studio["error_code"] is None
    assert studio["failure_step"] is None
    assert clock.sleeps
    assert [step["name"] for step in report["steps"]] == [
        "validate-local",
        "preflight",
        "studio-plan",
        "check_start_script",
        "stop_studio",
        "start_studio",
        "wait_studio",
        "verify_studio_version",
        "close",
    ]


def test_version_read_failure_before_stop_skips_stop_and_start(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    reader = FakeStudioReader([DeviceReadError("studio websocket unavailable", stage="versions")])
    report, session, reader = _run(script, config, reader=reader)

    assert report["exit_code"] == 1
    assert report["writes_performed"] is False
    assert session.closed is True
    assert reader.calls == 1
    assert not any(command.startswith("NAME=") for command, _ in session.commands)
    assert not any("nohup sh" in command for command, _ in session.commands)
    read = next(step for step in report["steps"] if step["name"] == "read_studio_version")
    assert read["ok"] is False
    assert read["error"]["code"] == "STUDIO_VERSION_READ_FAILED"
    assert report["studio"]["succeeded"] is False
    assert report["studio"]["error_code"] == "STUDIO_VERSION_READ_FAILED"
    assert report["studio"]["failure_step"] == "read_studio_version"


def test_refuses_to_stop_when_start_script_is_missing(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    session = FakeSession(script_present=False)
    report, session, _ = _run(script, config, session=session)

    assert report["exit_code"] == 2
    assert report["writes_performed"] is False
    assert session.closed is True
    assert not any(command.startswith("NAME=") for command, _ in session.commands)
    assert not any("nohup sh" in command for command, _ in session.commands)
    precheck = next(step for step in report["steps"] if step["name"] == "check_start_script")
    assert precheck["ok"] is False
    assert precheck["error"]["code"] == "STUDIO_START_SCRIPT_MISSING"


def test_unconfirmed_stop_does_not_start_another_instance(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    session = FakeSession(stop_raises=True)
    report, session, reader = _run(script, config, session=session)

    assert report["exit_code"] == 1
    assert session.closed is True
    assert reader.calls == 1
    assert any(command.startswith("NAME=") for command, _ in session.commands)
    assert not any("nohup sh" in command for command, _ in session.commands)
    stop = next(step for step in report["steps"] if step["name"] == "stop_studio")
    assert stop["ok"] is False
    assert stop["error"]["code"] == "STUDIO_STOP_NOT_CONFIRMED"
    assert report["studio"]["stop_message"].startswith("not confirmed:")
    assert report["studio"]["error_code"] == "STUDIO_STOP_NOT_CONFIRMED"
    assert report["studio"]["failure_step"] == "stop_studio"


def test_start_command_failure_stops_before_waiting(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    session = FakeSession(start_exit=3)
    report, _, reader = _run(script, config, session=session)

    assert report["exit_code"] == 1
    assert reader.calls == 1
    start = next(step for step in report["steps"] if step["name"] == "start_studio")
    assert start["ok"] is False
    assert start["error"]["code"] == "STUDIO_START_COMMAND_FAILED"
    assert start["detail"]["exit_status"] == 3


def test_wait_timeout_reports_studio_not_ready(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    clock = FakeClock()
    reader = FakeStudioReader(
        [
            Version.parse("2.8.2"),
            DeviceReadError("still starting", stage="versions"),
            DeviceReadError("still starting", stage="versions"),
            DeviceReadError("still starting", stage="versions"),
        ]
    )
    report, session, _ = _run(
        script,
        config,
        reader=reader,
        clock=clock,
        start_timeout_s=1.0,
        start_poll_s=0.5,
    )

    assert report["exit_code"] == 1
    assert session.closed is True
    wait = next(step for step in report["steps"] if step["name"] == "wait_studio")
    assert wait["ok"] is False
    assert wait["error"]["code"] == "STUDIO_NOT_READY"
    assert report["studio"]["waited_s"] == 1.0
    assert report["studio"]["read_attempts"] == 3


def test_version_change_is_reported_as_failure(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    reader = FakeStudioReader([Version.parse("2.8.2"), Version.parse("2.8.1")])
    report, _, _ = _run(script, config, reader=reader)

    assert report["exit_code"] == 1
    assert report["studio"]["version_matched"] is False
    verify = next(step for step in report["steps"] if step["name"] == "verify_studio_version")
    assert verify["ok"] is False
    assert verify["error"]["code"] == "STUDIO_VERSION_CHANGED"


def test_preflight_failure_skips_stop_and_start(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    report, session, reader = _run(
        script,
        config,
        preflight_error=DeviceIdentityError("unsupported arm model", stage="identity"),
    )

    assert report["exit_code"] == 1
    assert report["writes_performed"] is False
    assert session.closed is True
    assert reader.calls == 0
    assert not any(command.startswith("NAME=") for command, _ in session.commands)
    assert not any("nohup sh" in command for command, _ in session.commands)


def test_human_output_prints_restart_duration(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    clock = FakeClock()
    reader = FakeStudioReader(
        [
            Version.parse("2.8.2"),
            DeviceReadError("studio not accepting websocket yet", stage="versions"),
            Version.parse("2.8.2"),
        ]
    )
    report, _, _ = _run(script, config, reader=reader, clock=clock)

    script._print_human(report)
    output = capsys.readouterr().out
    assert "重启耗时：0.5s" in output


def test_start_only_preview_checks_gates_without_stopping_or_starting(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    report, session, reader = _run(
        script,
        config,
        start_only=True,
        preview_only=True,
        allow_studio_restart=False,
    )

    assert report["exit_code"] == 0
    assert report["mode"] == "preview"
    assert report["operation"] == "start-only"
    assert report["writes_performed"] is False
    assert report["rebooted"] is False
    assert session.connected is True
    assert session.closed is True
    assert reader.calls == 0
    commands = [command for command, _ in session.commands]
    assert commands == [f"test -f {REMOTE_START_SCRIPT} && echo present || echo absent"]
    assert not any(command.startswith("NAME=") for command in commands)
    assert not any("nohup sh" in command for command in commands)
    assert [step["name"] for step in report["steps"]] == [
        "connect",
        "identity",
        "start-script-precheck",
        "studio-start-skipped",
        "close",
    ]


def test_start_only_requires_allow_flag_before_starting(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    report, session, reader = _run(
        script,
        config,
        start_only=True,
        allow_studio_restart=False,
    )

    assert report["exit_code"] == 2
    assert report["writes_performed"] is False
    assert session.connected is True
    assert reader.calls == 0
    commands = [command for command, _ in session.commands]
    assert not any(command.startswith("NAME=") for command in commands)
    assert not any("nohup sh" in command for command in commands)
    assert [step["name"] for step in report["steps"]] == [
        "connect",
        "identity",
        "studio-start-skipped",
        "close",
    ]


def test_start_only_starts_without_stopping_and_verifies_readable_version(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    clock = FakeClock()
    reader = FakeStudioReader(
        [
            DeviceReadError("studio not accepting websocket yet", stage="versions"),
            Version.parse("2.8.0"),
        ]
    )
    report, session, reader = _run(
        script,
        config,
        start_only=True,
        reader=reader,
        clock=clock,
    )

    assert report["exit_code"] == 0
    assert report["mode"] == "studio-start"
    assert report["operation"] == "start-only"
    assert report["writes_performed"] is True
    assert report["rebooted"] is False
    assert report["plan"] is None
    assert session.connected is True
    assert session.closed is True
    assert reader.calls == 2

    commands = [command for command, _ in session.commands]
    assert not any(command.startswith("NAME=") for command in commands)
    assert not any(command.startswith("stop_studio") for command in commands)
    script_index = next(
        index for index, command in enumerate(commands) if command.startswith("test -f ")
    )
    start_index = next(index for index, command in enumerate(commands) if "nohup sh" in command)
    assert script_index < start_index
    start_command, start_sudo = session.commands[start_index]
    assert start_sudo is True
    assert f"nohup sh {REMOTE_START_SCRIPT}" in start_command
    assert "reboot" not in start_command.lower()
    assert [step["name"] for step in report["steps"]] == [
        "connect",
        "identity",
        "check_start_script",
        "start_studio",
        "wait_studio",
        "verify_studio_started",
        "close",
    ]

    studio = report["studio"]
    assert studio["version_before"] is None
    assert studio["version_after"]["normalized"] == "2.8.0"
    assert studio["version_matched"] is None
    assert studio["started"] is True
    assert studio["start_pid"] == "4321"
    assert studio["read_attempts"] == 2
    assert studio["waited_s"] is not None and studio["waited_s"] > 0
    assert studio["stop_message"] is None
    assert studio["succeeded"] is True
    assert studio["error_code"] is None
    assert studio["failure_step"] is None


def test_start_only_missing_script_reports_precondition_error(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    session = FakeSession(script_present=False)
    report, session, reader = _run(script, config, start_only=True, session=session)

    assert report["exit_code"] == 2
    assert report["writes_performed"] is False
    assert reader.calls == 0
    commands = [command for command, _ in session.commands]
    assert not any(command.startswith("NAME=") for command in commands)
    assert not any("nohup sh" in command for command in commands)
    failed = next(step for step in report["steps"] if step["name"] == "check_start_script")
    assert failed["ok"] is False
    assert failed["error"]["code"] == "STUDIO_START_SCRIPT_MISSING"
    assert report["studio"]["started"] is False
    assert report["studio"]["error_code"] == "STUDIO_START_SCRIPT_MISSING"
    assert report["studio"]["failure_step"] == "check_start_script"


def test_start_only_command_failure_reports_error(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    session = FakeSession(start_exit=3)
    report, _, reader = _run(script, config, start_only=True, session=session)

    assert report["exit_code"] == 1
    assert report["writes_performed"] is True
    assert reader.calls == 0
    assert not any(command.startswith("NAME=") for command, _ in session.commands)
    failed = next(step for step in report["steps"] if step["name"] == "start_studio")
    assert failed["ok"] is False
    assert failed["error"]["code"] == "STUDIO_START_COMMAND_FAILED"
    assert report["studio"]["started"] is False
    assert report["studio"]["error_code"] == "STUDIO_START_COMMAND_FAILED"
    assert report["studio"]["failure_step"] == "start_studio"


def test_start_only_timeout_reports_not_ready(
    script: ModuleType,
    app_config: Any,
    resource_tree: Path,
) -> None:
    del resource_tree
    config = script.studio_only_config(app_config)
    clock = FakeClock()
    reader = FakeStudioReader(
        [
            DeviceReadError("still starting", stage="versions"),
            DeviceReadError("still starting", stage="versions"),
            DeviceReadError("still starting", stage="versions"),
        ]
    )
    report, session, _ = _run(
        script,
        config,
        start_only=True,
        reader=reader,
        clock=clock,
        start_timeout_s=1.0,
        start_poll_s=0.5,
    )

    assert report["exit_code"] == 1
    assert report["writes_performed"] is True
    assert not any(command.startswith("NAME=") for command, _ in session.commands)
    assert report["studio"]["started"] is False
    assert report["studio"]["error_code"] == "STUDIO_NOT_READY"
    assert report["studio"]["failure_step"] == "wait_studio"
    assert report["studio"]["read_attempts"] == 3
    assert report["studio"]["waited_s"] == 1.0


def test_parser_defaults(script: ModuleType) -> None:
    args = script.build_parser().parse_args([])

    assert args.ip == "192.168.1.76"
    assert args.allow_studio_restart is False
    assert args.preview_only is False
    assert args.start_only is False
    assert not hasattr(args, "config")


def test_main_refuses_to_restart_without_explicit_flag(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_execute(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("execute must not be called before the flag check")

    monkeypatch.setattr(script, "execute", fail_execute)

    assert script.main(["--ip", IP]) == 2
    assert "--allow-studio-restart" in capsys.readouterr().err


def test_main_preview_only_and_restart_forward_to_execute(
    script: ModuleType,
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []

    def fake_execute(ip: str, config: Any, **kwargs: Any) -> dict[str, Any]:
        captured.append({"ip": ip, "config": config, **kwargs})
        return {"exit_code": 0}

    monkeypatch.setattr(script, "execute", fake_execute)
    config = load_config(config_file)
    monkeypatch.setattr(script, "_load_config", lambda: config)

    assert script.main(["--ip", IP, "--preview-only", "--json"]) == 0
    assert captured[-1]["ip"] == IP
    assert captured[-1]["preview_only"] is True
    assert captured[-1]["allow_studio_restart"] is False
    assert captured[-1]["config"].common.enabled_items == (UpgradeItemType.STUDIO,)

    assert script.main(["--ip", IP, "--allow-studio-restart", "--json"]) == 0
    assert captured[-1]["preview_only"] is False
    assert captured[-1]["allow_studio_restart"] is True
    assert captured[-1]["start_only"] is False

    assert script.main(["--ip", IP, "--start-only", "--preview-only", "--json"]) == 0
    assert captured[-1]["preview_only"] is True
    assert captured[-1]["allow_studio_restart"] is False
    assert captured[-1]["start_only"] is True

    assert script.main(["--ip", IP, "--start-only", "--allow-studio-restart", "--json"]) == 0
    assert captured[-1]["preview_only"] is False
    assert captured[-1]["allow_studio_restart"] is True
    assert captured[-1]["start_only"] is True
