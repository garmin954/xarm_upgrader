"""``scripts/hardware_studio_rollback.py`` 的单元测试。

用内存假设备验证 H8 回滚脚本的预检、注入顺序、回滚判定与清理；不连接真机。
真机结果记录在 ``docs/HARDWARE_TESTS.md``。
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
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import DeviceIdentityError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.results import (
    BatchResult,
    DeviceUpgradeResult,
    ModuleResult,
)
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.studio.package import KEY_FILES

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_studio_rollback.py"
IP = "192.168.1.76"
BACKUP = "/home/uf/.UFACTORY/xarm/software-bak"
SOFTWARE = "/home/uf/.UFACTORY/xarm/software"
SCRIPT_PATH = "/home/uf/install_studio.sh"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_studio_rollback", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_studio_rollback"] = module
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


def _plan(
    config: Any,
    *,
    state: ModuleState = ModuleState.READY,
    current: str = "2.8.0",
    extra: bool = False,
) -> UpgradePlan:
    target = config.target_for(UpgradeItemType.STUDIO)
    studio = UpgradeItem(
        item=UpgradeItemType.STUDIO,
        target_version=target,
        current_version=Version.parse(current),
        package=Package(
            item=UpgradeItemType.STUDIO,
            version=target,
            path=Path("packages/studio/xarmstudio-aarch64-2.8.2.tar.gz"),
        ),
        state=state,
    )
    items = [studio]
    if extra:
        items.append(
            UpgradeItem(
                item=UpgradeItemType.FIRMWARE,
                target_version=config.target_for(UpgradeItemType.FIRMWARE),
                current_version=Version.parse("2.8.2"),
                state=ModuleState.SKIPPED,
            )
        )
    return UpgradePlan(
        device=_device(),
        items=tuple(items),
        versions=DeviceVersions(studio=Version.parse(current)),
        requires_reboot=state is ModuleState.READY,
    )


def _sizes() -> dict[str, int]:
    return {relative: 1000 + index for index, (relative, _) in enumerate(KEY_FILES.values())}


class FakeSession:
    def __init__(
        self,
        *,
        paths: set[str] | None = None,
        sizes: dict[str, int] | None = None,
    ) -> None:
        self.paths = set(paths) if paths is not None else {SOFTWARE}
        self.sizes = dict(sizes or _sizes())
        self.commands: list[str] = []
        self.closed = False

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        del timeout_s, sudo
        self.commands.append(command)
        if command.startswith("test -e "):
            path = command.split()[2]
            return RemoteCommandResult(0, stdout="present\n" if path in self.paths else "absent\n")
        if command.startswith("mkdir "):
            path = command.split(maxsplit=1)[1]
            if path in self.paths:
                return RemoteCommandResult(1, stderr="exists")
            self.paths.add(path)
            return RemoteCommandResult(0)
        if command.startswith("rmdir "):
            path = command.split(maxsplit=1)[1]
            if path not in self.paths:
                return RemoteCommandResult(1, stderr="missing")
            self.paths.remove(path)
            return RemoteCommandResult(0)
        if "wc -c" in command:
            lines = "\n".join(f"{name} {size}" for name, size in self.sizes.items())
            return RemoteCommandResult(0, stdout=lines + "\n")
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
    def __init__(self, *, plan: UpgradePlan | None = None, error: Exception | None = None) -> None:
        self._plan = plan
        self._error = error

    def build_plan(self, session: FakeSession, request: Any) -> UpgradePlan:
        del request
        if self._error is not None:
            raise self._error
        assert self._plan is not None
        return self._plan


class FakeRunner:
    def __init__(
        self,
        result: BatchResult,
        *,
        on_call: Any = None,
        error: Exception | None = None,
    ) -> None:
        self._result = result
        self._on_call = on_call
        self._error = error
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        *,
        ips: tuple[str, ...],
        config: Any,
        cancellation: Any = None,
    ) -> BatchResult:
        self.calls.append({"ips": ips, "config": config, "cancellation": cancellation})
        if self._on_call is not None:
            self._on_call()
        if self._error is not None:
            raise self._error
        return self._result


def _failed_batch(
    message: str = "upload of install_studio.sh to /home/uf/install_studio.sh failed",
):
    return BatchResult(
        devices=(
            DeviceUpgradeResult(
                ip=IP,
                state=DeviceState.FAILED,
                modules=(
                    ModuleResult(
                        item=UpgradeItemType.STUDIO,
                        state=ModuleState.FAILED,
                        message=message,
                    ),
                ),
            ),
        )
    )


def _success_batch() -> BatchResult:
    return BatchResult(devices=(DeviceUpgradeResult(ip=IP, state=DeviceState.SUCCESS),))


def _run(
    script: ModuleType,
    config: Any,
    *,
    plan: UpgradePlan | None = None,
    preview_only: bool = False,
    allow_rollback_test: bool = True,
    result: BatchResult | None = None,
    runner: FakeRunner | None = None,
    session: FakeSession | None = None,
    preflight_error: Exception | None = None,
) -> tuple[dict[str, Any], FakeSession, FakeRunner]:
    session = session or FakeSession()
    runner = runner or FakeRunner(result or _failed_batch())
    report = script.execute(
        IP,
        config,
        preview_only=preview_only,
        allow_rollback_test=allow_rollback_test,
        factory=FakeFactory(session),
        preflight=FakePreflight(plan=plan, error=preflight_error),
        upgrade_runner=runner,
    )
    return report, session, runner


def test_preview_only_checks_preconditions_and_never_injects(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.studio_only_config(app_config)
    report, session, runner = _run(
        script,
        config,
        plan=_plan(config),
        preview_only=True,
        allow_rollback_test=False,
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is False
    assert runner.calls == []
    assert not any(command.startswith("mkdir ") for command in session.commands)
    assert session.closed is True


def test_preview_refuses_when_backup_already_exists(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.studio_only_config(app_config)
    report, session, runner = _run(
        script,
        config,
        plan=_plan(config),
        preview_only=True,
        allow_rollback_test=False,
        session=FakeSession(paths={BACKUP}),
    )

    assert report["exit_code"] == 2
    assert report["writes_performed"] is False
    assert runner.calls == []
    assert not any(command.startswith("mkdir ") for command in session.commands)


def test_preview_refuses_when_script_path_already_exists(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.studio_only_config(app_config)
    report, _, runner = _run(
        script,
        config,
        plan=_plan(config),
        preview_only=True,
        allow_rollback_test=False,
        session=FakeSession(paths={SCRIPT_PATH}),
    )

    assert report["exit_code"] == 2
    assert runner.calls == []


def test_rollback_test_injects_runs_and_restores(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.studio_only_config(app_config)
    session = FakeSession()

    def assert_blocker_present() -> None:
        assert SCRIPT_PATH in session.paths

    runner = FakeRunner(_failed_batch(), on_call=assert_blocker_present)
    report, session, runner = _run(
        script,
        config,
        plan=_plan(config),
        result=_failed_batch(),
        runner=runner,
        session=session,
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is True
    assert runner.calls[0]["config"].common.enabled_items == (UpgradeItemType.STUDIO,)
    assert SCRIPT_PATH not in session.paths
    assert report["rollback"]["ok"] is True
    assert report["rollback"]["failure_stage_match"] is True
    assert report["rollback"]["backup_absent"] is True
    assert report["rollback"]["software_exists"] is True
    assert report["rollback"]["key_files_match"] is True


def test_unexpected_success_fails_the_test(script: ModuleType, app_config: Any) -> None:
    config = script.studio_only_config(app_config)
    report, session, runner = _run(
        script,
        config,
        plan=_plan(config),
        result=_success_batch(),
    )

    assert report["exit_code"] == 1
    assert runner.calls
    assert SCRIPT_PATH not in session.paths
    assert report["rollback"]["ok"] is False
    assert report["rollback"]["batch_failed"] is False


def test_rollback_mismatch_fails_the_test(script: ModuleType, app_config: Any) -> None:
    config = script.studio_only_config(app_config)
    session = FakeSession()

    def change_sizes() -> None:
        session.sizes = {name: size + 1 for name, size in session.sizes.items()}

    runner = FakeRunner(_failed_batch(), on_call=change_sizes)
    report, session, _ = _run(
        script,
        config,
        plan=_plan(config),
        runner=runner,
        session=session,
    )

    assert report["exit_code"] == 1
    assert report["rollback"]["ok"] is False
    assert report["rollback"]["key_files_match"] is False
    assert SCRIPT_PATH not in session.paths


def test_runner_exception_still_cleans_the_blocker(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.studio_only_config(app_config)
    session = FakeSession()
    runner = FakeRunner(_failed_batch(), error=RuntimeError("runner exploded"))
    report, session, _ = _run(
        script,
        config,
        plan=_plan(config),
        runner=runner,
        session=session,
    )

    assert report["exit_code"] == 1
    assert SCRIPT_PATH not in session.paths
    assert report["batch"] is None
    assert report["rollback"]["ok"] is False


def test_skipped_plan_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.studio_only_config(app_config)
    report, session, runner = _run(
        script,
        config,
        plan=_plan(config, state=ModuleState.SKIPPED, current="2.8.2"),
    )

    assert report["exit_code"] == 2
    assert report["writes_performed"] is False
    assert runner.calls == []
    assert not any(command.startswith("mkdir ") for command in session.commands)


def test_plan_with_another_module_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.studio_only_config(app_config)
    report, _, runner = _run(
        script,
        config,
        plan=_plan(config, extra=True),
    )

    assert report["exit_code"] == 2
    assert runner.calls == []


def test_preview_identity_block_maps_to_exit_one(script: ModuleType, app_config: Any) -> None:
    config = script.studio_only_config(app_config)
    report, session, runner = _run(
        script,
        config,
        preflight_error=DeviceIdentityError(
            "controller SN does not identify a DG1000 controller",
            stage="identity",
        ),
    )

    assert report["exit_code"] == 1
    assert runner.calls == []
    assert report["plan"] is None
    assert not any(command.startswith("mkdir ") for command in session.commands)


def test_parser_defaults_point_at_the_rollback_rig(script: ModuleType) -> None:
    args = script.build_parser().parse_args([])

    assert args.ip == "192.168.1.76"
    assert not hasattr(args, "config")
    assert args.preview_only is False
    assert args.allow_rollback_test is False


def test_main_refuses_to_inject_without_the_explicit_flag(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_execute(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("execute must not be called before the flag check")

    monkeypatch.setattr(script, "execute", fail_execute)

    assert script.main(["--ip", IP]) == 2
    assert "--allow-rollback-test" in capsys.readouterr().err


def test_main_requires_the_confirmed_target_version(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_load(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("config must not be loaded before the confirmation check")

    monkeypatch.setattr(script, "_load_config", fail_load)

    assert script.main(["--ip", IP, "--allow-rollback-test"]) == 2
    assert "--confirm-version" in capsys.readouterr().err


def test_main_rejects_a_confirmation_that_does_not_match_the_config(
    script: ModuleType,
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_execute(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("execute must not be called for a mismatched target")

    monkeypatch.setattr(script, "execute", fail_execute)
    config = load_config(config_file)
    monkeypatch.setattr(script, "_load_config", lambda: config)

    code = script.main(
        [
            "--ip",
            IP,
            "--confirm-version",
            "2.7.1",
            "--allow-rollback-test",
        ]
    )

    assert code == 2
    assert "does not match" in capsys.readouterr().err


def test_main_preview_only_runs_without_write_authorization(
    script: ModuleType,
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_execute(ip: str, config: Any, **kwargs: Any) -> dict[str, Any]:
        captured.update(ip=ip, config=config, **kwargs)
        return {"exit_code": 0}

    monkeypatch.setattr(script, "execute", fake_execute)
    config = load_config(config_file)
    monkeypatch.setattr(script, "_load_config", lambda: config)

    code = script.main(["--ip", IP, "--preview-only", "--json"])

    assert code == 0
    assert captured["preview_only"] is True
    assert captured["config"].common.enabled_items == (UpgradeItemType.STUDIO,)


def test_main_injects_with_a_matching_target_and_a_cancellation_token(
    script: ModuleType,
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_execute(ip: str, config: Any, **kwargs: Any) -> dict[str, Any]:
        captured.update(ip=ip, config=config, **kwargs)
        return {"exit_code": 0}

    monkeypatch.setattr(script, "execute", fake_execute)
    config = load_config(config_file)
    monkeypatch.setattr(script, "_load_config", lambda: config)

    code = script.main(
        [
            "--ip",
            IP,
            "--confirm-version",
            "2.8.2",
            "--allow-rollback-test",
            "--json",
        ]
    )

    assert code == 0
    assert captured.get("preview_only") is not True
    assert captured["allow_rollback_test"] is True
    cancellation = captured["cancellation"]
    assert cancellation is not None
    assert cancellation.is_cancelled is False
