"""``scripts/hardware_post_reboot_verify.py`` 的单元测试。

用内存假设备验证 H11 脚本的计划契约、生产批次结果、boot_id 变化、CO0
恢复和电机断使能校验；不连接真机。真机结果记录在
``docs/HARDWARE_TESTS.md``。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from xarm_upgrader.config.loader import load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import DeviceReadError, VerificationError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.results import (
    BatchResult,
    DeviceUpgradeResult,
    ModuleResult,
)
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_post_reboot_verify.py"
IP = "192.168.1.76"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_post_reboot_verify", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_post_reboot_verify"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


@pytest.fixture
def config(config_file: Path) -> AppConfig:
    return load_config(config_file)


def _device() -> DeviceInfo:
    return DeviceInfo(
        ip=IP,
        arm_sn="XI130504F56A13",
        arm_model=ArmModel.XI1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=Architecture.AARCH64,
        axis_count=6,
        device_type=6,
    )


def _plan(
    config: AppConfig,
    *,
    ready: UpgradeItemType = UpgradeItemType.STUDIO,
    drop: UpgradeItemType | None = None,
    ready_state: ModuleState = ModuleState.READY,
    requires_reboot: bool = True,
) -> UpgradePlan:
    items: list[UpgradeItem] = []
    for item in config.common.enabled_items:
        if item is drop:
            continue
        target = config.target_for(item)
        items.append(
            UpgradeItem(
                item=item,
                target_version=target,
                current_version=target,
                state=ready_state if item is ready else ModuleState.SKIPPED,
            )
        )
    return UpgradePlan(
        device=_device(),
        items=tuple(items),
        versions=DeviceVersions(),
        requires_reboot=requires_reboot,
    )


def _batch(plan: UpgradePlan, *, failed: bool = False, cancelled: bool = False) -> BatchResult:
    modules: list[ModuleResult] = []
    for planned in plan.items:
        if failed and planned.item is UpgradeItemType.STUDIO:
            modules.append(
                ModuleResult(
                    item=planned.item,
                    state=ModuleState.FAILED,
                    current_version=planned.current_version,
                    target_version=planned.target_version,
                )
            )
        elif planned.state is ModuleState.READY:
            modules.append(
                ModuleResult(
                    item=planned.item,
                    state=ModuleState.VERIFIED,
                    current_version=planned.current_version,
                    target_version=planned.target_version,
                    verified_version=planned.target_version,
                )
            )
        else:
            modules.append(
                ModuleResult(
                    item=planned.item,
                    state=ModuleState.SKIPPED,
                    current_version=planned.current_version,
                    target_version=planned.target_version,
                    verified_version=planned.target_version,
                )
            )
    state = DeviceState.FAILED if failed else DeviceState.SUCCESS
    return BatchResult(
        devices=(DeviceUpgradeResult(ip=IP, state=state, modules=tuple(modules)),),
        cancelled=cancelled,
    )


class FakeSession:
    def __init__(self, boot_id: str) -> None:
        self.ip = IP
        self.boot_id = boot_id
        self.closed = False

    def connect(self, timeout_s: float) -> None:
        del timeout_s

    def read_architecture(self) -> Architecture:
        return Architecture.AARCH64

    def read_identity(self) -> DeviceInfo:
        return _device()

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        del command, timeout_s, sudo
        return RemoteCommandResult(exit_status=0, stdout=f"{self.boot_id}\n")

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        return (False,) * 6

    def close(self) -> None:
        self.closed = True


class FakeFactory:
    def __init__(self, boot_ids: list[str]) -> None:
        self._boot_ids = list(boot_ids)
        self.sessions: list[FakeSession] = []

    def open(self, ip: str, *, config: Any) -> FakeSession:
        del ip, config
        boot_id = self._boot_ids.pop(0) if self._boot_ids else "boot-extra"
        session = FakeSession(boot_id)
        self.sessions.append(session)
        return session


class FakePlanBuilder:
    def __init__(self, plan: UpgradePlan) -> None:
        self._plan = plan

    def build_plan(self, session: Any, request: Any) -> UpgradePlan:
        del session, request
        return self._plan


class FakeRunner:
    def __init__(self, batch: BatchResult, co0_state: dict[str, Any]) -> None:
        self._batch = batch
        self._co0_state = co0_state
        self.calls = 0

    def __call__(
        self,
        ips: tuple[str, ...],
        *,
        config: AppConfig,
        cancellation: Any = None,
        factory: Any = None,
    ) -> BatchResult:
        del ips, config, cancellation, factory
        self.calls += 1
        # 模拟生产 VerificationService 在复检结束后恢复 CO0。
        self._co0_state["co0"] = 0
        return self._batch


class FakeCo0:
    def __init__(self, state: dict[str, Any], *, fail_set: bool = False) -> None:
        self._state = state
        self._fail_set = fail_set
        self.connected = False

    def connect(self) -> None:
        self.connected = True

    def close(self) -> None:
        self.connected = False

    def read(self) -> dict[str, Any]:
        return dict(self._state)

    def set(self, value: int) -> None:
        self._state["co0"] = value
        if self._fail_set and value == 1:
            raise VerificationError("write failed after applying", stage="h11-co0")


def _co0_factory(state: dict[str, Any], *, fail_set: bool = False):
    def make(ip: str) -> FakeCo0:
        del ip
        return FakeCo0(state, fail_set=fail_set)

    return make


def _initial_co0() -> dict[str, Any]:
    return {
        "co0": 0,
        "co0_function": 0,
        "module_state": 0,
        "module_error": 0,
        "source": "fake",
    }


# ---------------------------------------------------------------------------
# 计划契约
# ---------------------------------------------------------------------------


def test_plan_contract_accepts_one_studio_ready(script: ModuleType, config: AppConfig) -> None:
    assert script._plan_problems(_plan(config), config) == []


def test_plan_contract_rejects_missing_module(script: ModuleType, config: AppConfig) -> None:
    problems = script._plan_problems(_plan(config, drop=UpgradeItemType.PWR), config)
    assert any("plan items" in problem for problem in problems)


def test_plan_contract_rejects_all_skipped(script: ModuleType, config: AppConfig) -> None:
    plan = _plan(config)
    skipped = tuple(
        UpgradeItem(
            item=item.item,
            target_version=item.target_version,
            current_version=item.current_version,
            state=ModuleState.SKIPPED,
        )
        for item in plan.items
    )
    problems = script._plan_problems(
        UpgradePlan(
            device=plan.device,
            items=skipped,
            versions=plan.versions,
            requires_reboot=False,
        ),
        config,
    )
    assert any("exactly one READY" in problem for problem in problems)
    assert any("must require" in problem for problem in problems)


def test_plan_contract_rejects_non_studio_ready(script: ModuleType, config: AppConfig) -> None:
    problems = script._plan_problems(_plan(config, ready=UpgradeItemType.FIRMWARE), config)
    assert any("studio" in problem for problem in problems)


# ---------------------------------------------------------------------------
# 批次结果
# ---------------------------------------------------------------------------


def test_validate_batch_accepts_expected_results(script: ModuleType, config: AppConfig) -> None:
    plan = _plan(config)
    assert script._validate_batch(_batch(plan), plan) == []


def test_validate_batch_rejects_changed_skipped_version(
    script: ModuleType, config: AppConfig
) -> None:
    plan = _plan(config)
    batch = _batch(plan)
    device = batch.devices[0]
    modules = tuple(
        ModuleResult(
            item=module.item,
            state=module.state,
            current_version=module.current_version,
            target_version=module.target_version,
            verified_version=(
                Version.parse("5.0.18")
                if module.item is UpgradeItemType.SERVO
                else module.verified_version
            ),
        )
        for module in device.modules
    )
    changed = BatchResult(
        devices=(DeviceUpgradeResult(ip=IP, state=device.state, modules=modules),)
    )
    problems = script._validate_batch(changed, plan)
    assert any("servo" in problem and "expected unchanged" in problem for problem in problems)


def test_validate_batch_rejects_failed_studio(script: ModuleType, config: AppConfig) -> None:
    plan = _plan(config)
    problems = script._validate_batch(_batch(plan, failed=True), plan)
    assert any("studio" in problem for problem in problems)


# ---------------------------------------------------------------------------
# 完整执行
# ---------------------------------------------------------------------------


def test_execute_happy_path_restores_co0_and_checks_six_modules(
    script: ModuleType, config: AppConfig
) -> None:
    plan = _plan(config)
    co0_state = _initial_co0()
    runner = FakeRunner(_batch(plan), co0_state)
    report = script.execute(
        IP,
        config,
        factory=FakeFactory(["boot-before", "boot-after"]),
        plan_builder=FakePlanBuilder(plan),
        upgrade_runner=runner,
        co0_factory=_co0_factory(co0_state),
    )

    assert report["succeeded"] is True
    assert report["exit_code"] == 0
    assert runner.calls == 1
    assert report["co0"]["written"] is True
    assert report["co0"]["after_batch"] == 0
    assert report["co0"]["restored"] == 0
    assert report["before"]["boot_id"] == "boot-before"
    assert report["after"]["boot_id"] == "boot-after"
    assert [item["item"] for item in report["batch"]["devices"][0]["modules"]] == [
        "firmware",
        "studio",
        "servo",
        "end_io",
        "safe",
        "pwr",
    ]
    assert all(not value for value in report["after"]["motor_states"])


def test_preview_only_builds_plan_and_restores_co0_without_running(
    script: ModuleType, config: AppConfig
) -> None:
    plan = _plan(config)
    co0_state = _initial_co0()
    runner = FakeRunner(_batch(plan), co0_state)
    report = script.execute(
        IP,
        config,
        preview_only=True,
        factory=FakeFactory(["boot-before"]),
        plan_builder=FakePlanBuilder(plan),
        upgrade_runner=runner,
        co0_factory=_co0_factory(co0_state),
    )

    assert report["succeeded"] is True
    assert report["exit_code"] == 0
    assert runner.calls == 0
    assert report["co0"]["written"] is True
    assert report["co0"]["restored"] == 0


def test_co0_set_failure_still_restores_and_does_not_run(
    script: ModuleType, config: AppConfig
) -> None:
    plan = _plan(config)
    co0_state = _initial_co0()
    runner = FakeRunner(_batch(plan), co0_state)
    report = script.execute(
        IP,
        config,
        factory=FakeFactory([]),
        plan_builder=FakePlanBuilder(plan),
        upgrade_runner=runner,
        co0_factory=_co0_factory(co0_state, fail_set=True),
    )

    assert report["succeeded"] is False
    assert runner.calls == 0
    assert report["co0"]["written"] is True
    assert report["co0"]["restored"] == 0
    assert any(step["name"] == "co0-restore" and step["ok"] for step in report["steps"])


def test_batch_failure_is_reported(script: ModuleType, config: AppConfig) -> None:
    plan = _plan(config)
    co0_state = _initial_co0()
    runner = FakeRunner(_batch(plan, failed=True), co0_state)
    report = script.execute(
        IP,
        config,
        factory=FakeFactory(["boot-before", "boot-after"]),
        plan_builder=FakePlanBuilder(plan),
        upgrade_runner=runner,
        co0_factory=_co0_factory(co0_state),
    )

    assert report["succeeded"] is False
    assert report["exit_code"] == 1
    assert report["co0"]["restored"] == 0


def test_co0_controller_rejects_a_disconnected_sdk(script: ModuleType) -> None:
    """重启后旧 SDK 连接仍缓存 report_data，不能把缓存值当成实际 CO0。"""

    class DisconnectedApi:
        connected = False

    controller = script.XArmCo0Controller(IP)
    controller._api = DisconnectedApi()  # 直接构造断连状态

    with pytest.raises(DeviceReadError):
        controller.read()


def test_main_requires_co0_acknowledgement(script: ModuleType, capsys: Any) -> None:
    assert script.main(["--preview-only"]) == 2
    assert "--ack-co0-preflight" in capsys.readouterr().err
