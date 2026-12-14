"""``scripts/hardware_all_skipped.py`` 的单元测试。

用内存假设备验证 H12 全部跳过脚本的计划契约、只读代理、批次结果与环境
校验；不连接真机。真机结果记录在 ``docs/HARDWARE_TESTS.md``。
"""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import ConfigurationError, DeviceIdentityError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.results import (
    BatchResult,
    DeviceUpgradeResult,
    ModuleResult,
)
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_all_skipped.py"
IP = "192.168.1.76"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_all_skipped", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_all_skipped"] = module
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
    states: dict[UpgradeItemType, ModuleState] | None = None,
    requires_reboot: bool = False,
    drop_last: bool = False,
    bad_target: bool = False,
) -> UpgradePlan:
    enabled = list(config.common.enabled_items)
    if drop_last:
        enabled = enabled[:-1]
    items: list[UpgradeItem] = []
    for item in enabled:
        target = config.target_for(item)
        if bad_target and item is UpgradeItemType.FIRMWARE:
            target = Version.parse("2.7.1")
        items.append(
            UpgradeItem(
                item=item,
                target_version=target,
                current_version=target,
                state=(states or {}).get(item, ModuleState.SKIPPED),
            )
        )
    return UpgradePlan(
        device=_device(),
        items=tuple(items),
        versions=DeviceVersions(),
        requires_reboot=requires_reboot,
    )


@dataclass
class FakeEnv:
    boot_id: str = "boot-1"
    lock_present: bool = False


class FakeSession:
    def __init__(self, env: FakeEnv) -> None:
        self.env = env
        self.commands: list[str] = []
        self.connected = False
        self.closed = False

    def connect(self, timeout_s: float) -> None:
        del timeout_s
        self.connected = True

    def close(self) -> None:
        self.closed = True

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        del timeout_s, sudo
        self.commands.append(command)
        if command.startswith("cat /proc/sys/kernel/random/boot_id"):
            return RemoteCommandResult(0, stdout=f"{self.env.boot_id}\n")
        if command.startswith("test -e "):
            state = "present" if self.env.lock_present else "absent"
            return RemoteCommandResult(0, stdout=f"{state}\n")
        return RemoteCommandResult(0)


class FakeFactory:
    def __init__(self, env: FakeEnv | None = None) -> None:
        self.env = env or FakeEnv()
        self.sessions: list[FakeSession] = []

    def open(self, ip: str, *, config: Any) -> FakeSession:
        del ip, config
        session = FakeSession(self.env)
        self.sessions.append(session)
        return session


class FakePreflight:
    def __init__(self, *, plan: UpgradePlan | None = None, error: Exception | None = None) -> None:
        self._plan = plan
        self._error = error

    def build_plan(self, session: FakeSession, request: Any) -> UpgradePlan:
        del session, request
        if self._error is not None:
            raise self._error
        assert self._plan is not None
        return self._plan


class FakeRunner:
    def __init__(
        self,
        outcome: Any = None,
        *,
        on_call: Any = None,
        error: Exception | None = None,
    ) -> None:
        self._outcome = outcome
        self._on_call = on_call
        self._error = error
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        *,
        ip: str,
        config: Any,
        factory: Any,
        cancellation: Any = None,
    ) -> Any:
        self.calls.append(
            {"ip": ip, "config": config, "factory": factory, "cancellation": cancellation}
        )
        if self._on_call is not None:
            self._on_call()
        if self._error is not None:
            raise self._error
        return self._outcome


def _batch(
    config: Any,
    *,
    state: DeviceState = DeviceState.NO_UPGRADE_REQUIRED,
    module_state: ModuleState = ModuleState.SKIPPED,
    cancelled: bool = False,
) -> BatchResult:
    modules = tuple(
        ModuleResult(item=item, state=module_state, current_version=None, target_version=None)
        for item in config.common.enabled_items
    )
    return BatchResult(
        devices=(DeviceUpgradeResult(ip=IP, state=state, modules=modules),),
        cancelled=cancelled,
    )


def _outcome(script: ModuleType, batch: BatchResult, blocked: tuple[str, ...] = ()) -> Any:
    return script.BatchOutcome(batch=batch, guard=script.GuardRecord(blocked=blocked))


def _step(report: dict[str, Any], name: str) -> dict[str, Any]:
    return next(step for step in report["steps"] if step["name"] == name)


def _run(
    script: ModuleType,
    config: Any,
    *,
    plan: UpgradePlan | None = None,
    preview_only: bool = False,
    outcome: Any = None,
    runner: FakeRunner | None = None,
    env: FakeEnv | None = None,
    factory: FakeFactory | None = None,
    preflight_error: Exception | None = None,
) -> tuple[dict[str, Any], FakeFactory, FakeRunner]:
    fake_factory = factory or FakeFactory(env)
    fake_runner = runner or FakeRunner(outcome or _outcome(script, _batch(config)))
    report = script.execute(
        IP,
        config,
        preview_only=preview_only,
        factory=fake_factory,
        preflight=FakePreflight(plan=plan, error=preflight_error),
        batch_runner=fake_runner,
    )
    return report, fake_factory, fake_runner


def test_preview_reports_all_skipped_without_running_the_batch(
    script: ModuleType,
    app_config: Any,
) -> None:
    report, factory, runner = _run(
        script,
        app_config,
        plan=_plan(app_config),
        preview_only=True,
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is False
    assert report["batch"] is None
    assert report["guard"] is None
    assert runner.calls == []
    assert len(factory.sessions) == 1, "预览只打开一个会话"
    assert factory.sessions[0].closed is True


def test_all_skipped_run_reports_no_upgrade_required(
    script: ModuleType,
    app_config: Any,
) -> None:
    report, factory, runner = _run(
        script,
        app_config,
        plan=_plan(app_config),
        outcome=_outcome(script, _batch(app_config)),
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is False
    assert len(runner.calls) == 1
    assert runner.calls[0]["config"].common.enabled_items == app_config.common.enabled_items
    assert len(factory.sessions) == 2, "批次前与批次后各打开一个会话"
    assert all(session.closed for session in factory.sessions)
    assert report["batch"]["devices"][0]["state"] == DeviceState.NO_UPGRADE_REQUIRED.value
    assert report["environment"]["before"]["boot_id"] == "boot-1"
    assert report["environment"]["after"]["boot_id"] == "boot-1"


def test_ready_item_is_refused_before_running_the_batch(
    script: ModuleType,
    app_config: Any,
) -> None:
    report, factory, runner = _run(
        script,
        app_config,
        plan=_plan(app_config, states={UpgradeItemType.FIRMWARE: ModuleState.READY}),
    )

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert len(factory.sessions) == 1
    assert _step(report, "all-skipped-plan")["error"]["code"] == "PLAN_NOT_ALL_SKIPPED"


def test_missing_module_is_refused(script: ModuleType, app_config: Any) -> None:
    report, _, runner = _run(script, app_config, plan=_plan(app_config, drop_last=True))

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert _step(report, "all-skipped-plan")["error"]["code"] == "PLAN_MODULES_MISMATCH"


def test_target_mismatch_is_refused(script: ModuleType, app_config: Any) -> None:
    report, _, runner = _run(script, app_config, plan=_plan(app_config, bad_target=True))

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert _step(report, "all-skipped-plan")["error"]["code"] == "PLAN_TARGET_MISMATCH"


def test_all_skipped_plan_with_reboot_flag_is_refused(
    script: ModuleType,
    app_config: Any,
) -> None:
    report, _, runner = _run(
        script,
        app_config,
        plan=_plan(app_config, requires_reboot=True),
    )

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert _step(report, "all-skipped-plan")["error"]["code"] == "PLAN_REQUIRES_REBOOT"


def test_existing_lock_before_the_batch_is_refused(
    script: ModuleType,
    app_config: Any,
) -> None:
    env = FakeEnv(lock_present=True)
    report, _, runner = _run(
        script,
        app_config,
        plan=_plan(app_config),
        env=env,
    )

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert _step(report, "precheck-lock")["error"]["code"] == "LOCK_PRESENT"


def test_reboot_during_the_batch_fails_the_test(
    script: ModuleType,
    app_config: Any,
) -> None:
    env = FakeEnv()

    def reboot_device() -> None:
        env.boot_id = "boot-2"

    runner = FakeRunner(_outcome(script, _batch(app_config)), on_call=reboot_device)
    report, _, _ = _run(
        script,
        app_config,
        plan=_plan(app_config),
        runner=runner,
        env=env,
    )

    assert report["exit_code"] == 1
    assert _step(report, "verify-no-reboot-no-lock")["error"]["code"] == "ENVIRONMENT_CHANGED"
    assert report["environment"]["after"]["boot_id"] == "boot-2"


def test_lock_left_behind_fails_the_test(
    script: ModuleType,
    app_config: Any,
) -> None:
    env = FakeEnv()

    def create_lock() -> None:
        env.lock_present = True

    runner = FakeRunner(_outcome(script, _batch(app_config)), on_call=create_lock)
    report, _, _ = _run(
        script,
        app_config,
        plan=_plan(app_config),
        runner=runner,
        env=env,
    )

    assert report["exit_code"] == 1
    assert _step(report, "verify-no-reboot-no-lock")["error"]["code"] == "ENVIRONMENT_CHANGED"


def test_guarded_write_attempt_fails_the_test(
    script: ModuleType,
    app_config: Any,
) -> None:
    report, _, _ = _run(
        script,
        app_config,
        plan=_plan(app_config),
        outcome=_outcome(script, _batch(app_config), blocked=("acquire_upgrade_lock",)),
    )

    assert report["exit_code"] == 1
    assert report["guard"]["blocked"] == ["acquire_upgrade_lock"]
    assert _step(report, "verify-no-reboot-no-lock")["error"]["code"] == "ENVIRONMENT_CHANGED"


def test_batch_with_success_state_fails_the_test(
    script: ModuleType,
    app_config: Any,
) -> None:
    report, _, _ = _run(
        script,
        app_config,
        plan=_plan(app_config),
        outcome=_outcome(script, _batch(app_config, state=DeviceState.SUCCESS)),
    )

    assert report["exit_code"] == 1
    assert _step(report, "verify-batch")["error"]["code"] == "BATCH_NOT_NO_UPGRADE_REQUIRED"


def test_batch_with_a_non_skipped_module_fails_the_test(
    script: ModuleType,
    app_config: Any,
) -> None:
    report, _, _ = _run(
        script,
        app_config,
        plan=_plan(app_config),
        outcome=_outcome(script, _batch(app_config, module_state=ModuleState.INSTALLED)),
    )

    assert report["exit_code"] == 1
    assert _step(report, "verify-batch")["error"]["code"] == "BATCH_NOT_NO_UPGRADE_REQUIRED"


def test_cancelled_batch_fails_the_test(script: ModuleType, app_config: Any) -> None:
    report, _, _ = _run(
        script,
        app_config,
        plan=_plan(app_config),
        outcome=_outcome(script, _batch(app_config, cancelled=True)),
    )

    assert report["exit_code"] == 1
    assert _step(report, "verify-batch")["error"]["code"] == "BATCH_NOT_NO_UPGRADE_REQUIRED"


def test_runner_exception_fails_without_an_after_probe(
    script: ModuleType,
    app_config: Any,
) -> None:
    runner = FakeRunner(error=RuntimeError("runner exploded"))
    report, factory, _ = _run(
        script,
        app_config,
        plan=_plan(app_config),
        runner=runner,
    )

    assert report["exit_code"] == 1
    assert report["batch"] is None
    assert report["environment"]["after"] is None
    assert len(factory.sessions) == 1


def test_preview_identity_error_maps_to_exit_one(
    script: ModuleType,
    app_config: Any,
) -> None:
    report, _, runner = _run(
        script,
        app_config,
        preflight_error=DeviceIdentityError(
            "controller SN does not identify a DG1000 controller",
            stage="identity",
        ),
    )

    assert report["exit_code"] == 1
    assert runner.calls == []
    assert report["plan"] is None


def test_read_only_proxy_blocks_write_entries(script: ModuleType) -> None:
    guard = script._MutableGuard()
    proxy = script.ReadOnlySession(FakeSession(FakeEnv()), guard)

    with pytest.raises(ConfigurationError):
        proxy.acquire_upgrade_lock()
    with pytest.raises(ConfigurationError):
        proxy.upload_file(Path("package.tar.gz"), "/tmp/package.tar.gz", timeout_s=1.0)
    with pytest.raises(ConfigurationError):
        proxy.reboot()

    assert guard.blocked == ["acquire_upgrade_lock", "upload_file", "reboot"]


def test_parser_defaults_point_at_the_h12_rig(script: ModuleType) -> None:
    args = script.build_parser().parse_args([])

    assert args.ip == "192.168.1.76"
    assert not hasattr(args, "config")
    assert args.preview_only is False


def test_main_preview_only_does_not_pass_a_cancellation_token(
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
    assert "cancellation" not in captured


def test_main_run_passes_a_cancellation_token(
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

    code = script.main(["--ip", IP, "--json"])

    assert code == 0
    assert captured.get("preview_only") is not True
    cancellation = captured["cancellation"]
    assert cancellation is not None
    assert cancellation.is_cancelled is False
