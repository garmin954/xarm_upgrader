"""``scripts/hardware_safe_pwr_upgrade.py`` 的单元测试。

用内存假设备验证 Safe（板号 10）/ PWR（板号 11）脚本的计划契约、授权
前置、生产批次接线与失败语义；不连接真机。真机结果记录在
``docs/HARDWARE_TESTS.md``。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from xarm_upgrader.application.preflight_service import LocalResourceReport
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import DeviceIdentityError
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.results import (
    BatchResult,
    DeviceUpgradeResult,
    ModuleResult,
)
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_safe_pwr_upgrade.py"
IP = "192.168.1.76"
SAFE = UpgradeItemType.SAFE
PWR = UpgradeItemType.PWR
ITEMS = (SAFE, PWR)
CURRENT = {SAFE: "5.6.14", PWR: "5.5.4"}
BOARD_IDS = {SAFE: 10, PWR: 11}


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_safe_pwr_upgrade", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_safe_pwr_upgrade"] = module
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
    item: UpgradeItemType,
    *,
    current: str | None = None,
    state: ModuleState = ModuleState.READY,
    package: bool = True,
    extra: bool = False,
    bad_target: bool = False,
) -> UpgradePlan:
    target = config.target_for(item)
    if bad_target:
        target = Version.parse("5.0.0")
    planned = UpgradeItem(
        item=item,
        target_version=target,
        current_version=Version.parse(current or CURRENT[item]),
        package=(
            Package(
                item=item,
                version=target,
                path=Path(f"packages/driver/{item.value}/xArmApp.bin"),
            )
            if package and state is ModuleState.READY
            else None
        ),
        state=state,
    )
    items = [planned]
    if extra:
        items.append(
            UpgradeItem(
                item=UpgradeItemType.FIRMWARE,
                target_version=Version.parse("2.8.2"),
                current_version=Version.parse("2.8.2"),
                state=ModuleState.SKIPPED,
            )
        )
    return UpgradePlan(
        device=_device(),
        items=tuple(items),
        versions=DeviceVersions(
            safe=Version.parse(CURRENT[SAFE]),
            pwr=Version.parse(CURRENT[PWR]),
        ),
        requires_reboot=state is ModuleState.READY,
    )


class FakeSession:
    def __init__(self) -> None:
        self.closed = False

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

    def validate_local_resources(self, config: Any) -> LocalResourceReport:
        del config
        return LocalResourceReport(checked=(Path("tools/arm_tool.tar.gz"),), warnings=())

    def build_plan(self, session: FakeSession, request: Any) -> UpgradePlan:
        del session, request
        if self._error is not None:
            raise self._error
        assert self._plan is not None
        return self._plan


class FakeRunner:
    def __init__(
        self,
        result: BatchResult,
        *,
        error: Exception | None = None,
    ) -> None:
        self._result = result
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
        if self._error is not None:
            raise self._error
        return self._result


def _batch(
    config: Any,
    item: UpgradeItemType,
    *,
    device_state: DeviceState = DeviceState.SUCCESS,
    module_state: ModuleState = ModuleState.VERIFIED,
    cancelled: bool = False,
) -> BatchResult:
    device = DeviceUpgradeResult(
        ip=IP,
        state=device_state,
        modules=(
            ModuleResult(
                item=item,
                state=module_state,
                target_version=config.target_for(item),
                verified_version=(
                    config.target_for(item) if module_state is ModuleState.VERIFIED else None
                ),
            ),
        ),
    )
    return BatchResult(devices=(device,), cancelled=cancelled)


def _run(
    script: ModuleType,
    config: Any,
    item: UpgradeItemType,
    *,
    plan: UpgradePlan | None = None,
    preview_only: bool = False,
    allow_write: bool = True,
    ack_platform_recovery: bool = True,
    result: BatchResult | None = None,
    runner: FakeRunner | None = None,
    session: FakeSession | None = None,
    preflight_error: Exception | None = None,
) -> tuple[dict[str, Any], FakeSession, FakeRunner]:
    fake_session = session or FakeSession()
    fake_runner = runner or FakeRunner(result or _batch(config, item))
    report = script.execute(
        IP,
        config,
        item=item,
        preview_only=preview_only,
        allow_write=allow_write,
        ack_platform_recovery=ack_platform_recovery,
        factory=FakeFactory(fake_session),
        preflight=FakePreflight(plan=plan, error=preflight_error),
        upgrade_runner=fake_runner,
    )
    return report, fake_session, fake_runner


def _step(report: dict[str, Any], name: str) -> dict[str, Any]:
    return next(step for step in report["steps"] if step["name"] == name)


@pytest.mark.parametrize("item", ITEMS)
def test_preview_ready_does_not_write(script: ModuleType, app_config: Any, item: Any) -> None:
    config = script.item_only_config(app_config, item)
    report, session, runner = _run(
        script,
        config,
        item,
        plan=_plan(config, item),
        preview_only=True,
        allow_write=False,
        ack_platform_recovery=False,
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is False
    assert session.closed is True
    assert runner.calls == []
    detail = _step(report, f"{item.value}-only-plan")["detail"]
    assert detail["board_id"] == BOARD_IDS[item]


@pytest.mark.parametrize("item", ITEMS)
def test_preview_skipped_plan_reports_no_write(
    script: ModuleType, app_config: Any, item: Any
) -> None:
    config = script.item_only_config(app_config, item)
    target = config.target_for(item).normalized
    report, _, runner = _run(
        script,
        config,
        item,
        plan=_plan(config, item, current=target, state=ModuleState.SKIPPED, package=False),
        preview_only=True,
        allow_write=False,
        ack_platform_recovery=False,
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is False
    assert runner.calls == []


@pytest.mark.parametrize("item", ITEMS)
def test_actual_run_calls_production_batch_once(
    script: ModuleType, app_config: Any, item: Any
) -> None:
    config = script.item_only_config(app_config, item)
    report, session, runner = _run(script, config, item, plan=_plan(config, item))

    assert report["exit_code"] == 0
    assert report["writes_performed"] is True
    assert session.closed is True
    assert len(runner.calls) == 1
    assert runner.calls[0]["ips"] == (IP,)
    assert runner.calls[0]["config"].common.enabled_items == (item,)
    assert report["batch"]["succeeded"] is True
    assert report["batch"]["devices"][0]["modules"][0]["state"] == ModuleState.VERIFIED.value


def test_actual_failure_returns_exit_one(script: ModuleType, app_config: Any) -> None:
    config = script.item_only_config(app_config, SAFE)
    result = _batch(config, SAFE, device_state=DeviceState.FAILED, module_state=ModuleState.FAILED)
    report, _, _ = _run(script, config, SAFE, plan=_plan(config, SAFE), result=result)

    assert report["exit_code"] == 1
    assert report["writes_performed"] is True
    assert report["batch"]["succeeded"] is False


def test_cancelled_batch_returns_exit_one(script: ModuleType, app_config: Any) -> None:
    config = script.item_only_config(app_config, PWR)
    result = _batch(config, PWR, cancelled=True)
    report, _, _ = _run(script, config, PWR, plan=_plan(config, PWR), result=result)

    assert report["exit_code"] == 1


def test_plan_with_another_module_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.item_only_config(app_config, SAFE)
    report, _, runner = _run(script, config, SAFE, plan=_plan(config, SAFE, extra=True))

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert _step(report, "safe-only-plan")["error"]["code"] == "PLAN_NOT_ITEM_ONLY"


def test_plan_target_mismatch_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.item_only_config(app_config, PWR)
    report, _, runner = _run(script, config, PWR, plan=_plan(config, PWR, bad_target=True))

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert _step(report, "pwr-only-plan")["error"]["code"] == "PLAN_TARGET_MISMATCH"


def test_ready_plan_without_package_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.item_only_config(app_config, SAFE)
    report, _, runner = _run(script, config, SAFE, plan=_plan(config, SAFE, package=False))

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert _step(report, "safe-only-plan")["error"]["code"] == "PLAN_PACKAGE_MISSING"


def test_invalid_plan_state_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.item_only_config(app_config, SAFE)
    report, _, runner = _run(
        script,
        config,
        SAFE,
        plan=_plan(config, SAFE, state=ModuleState.BLOCKED, package=False),
    )

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert _step(report, "safe-only-plan")["error"]["code"] == "PLAN_STATE_INVALID"


@pytest.mark.parametrize("item", ITEMS)
def test_missing_write_authorization_is_refused(
    script: ModuleType, app_config: Any, item: Any
) -> None:
    config = script.item_only_config(app_config, item)
    report, _, runner = _run(
        script,
        config,
        item,
        plan=_plan(config, item),
        allow_write=False,
    )

    assert report["exit_code"] == 2
    assert runner.calls == []
    error = _step(report, "write-authorized")["error"]
    assert error["code"] == "BOARD_WRITE_NOT_AUTHORIZED"
    assert f"--allow-{item.value}-write" in error["message"]


def test_missing_recovery_ack_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.item_only_config(app_config, SAFE)
    report, _, runner = _run(
        script,
        config,
        SAFE,
        plan=_plan(config, SAFE),
        ack_platform_recovery=False,
    )

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert (
        _step(report, "write-authorized")["error"]["code"] == "PLATFORM_RECOVERY_NOT_ACKNOWLEDGED"
    )


def test_unsupported_item_is_refused_before_connecting(
    script: ModuleType,
    app_config: Any,
) -> None:
    report, session, runner = _run(
        script,
        app_config,
        UpgradeItemType.END_IO,
        plan=_plan(app_config, SAFE),
    )

    assert report["exit_code"] == 2
    assert report["writes_performed"] is False
    assert session.closed is False
    assert runner.calls == []
    assert _step(report, "item-supported")["error"]["code"] == "ITEM_NOT_SUPPORTED"


def test_preview_identity_error_maps_to_exit_one(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.item_only_config(app_config, SAFE)
    report, _, runner = _run(
        script,
        config,
        SAFE,
        preflight_error=DeviceIdentityError(
            "controller SN does not identify a DG1000 controller",
            stage="identity",
        ),
    )

    assert report["exit_code"] == 1
    assert report["plan"] is None
    assert runner.calls == []


def test_runner_exception_maps_to_exit_one(script: ModuleType, app_config: Any) -> None:
    config = script.item_only_config(app_config, SAFE)
    runner = FakeRunner(_batch(config, SAFE), error=RuntimeError("runner exploded"))
    report, _, _ = _run(script, config, SAFE, plan=_plan(config, SAFE), runner=runner)

    assert report["exit_code"] == 1
    assert report["batch"] is None
    assert _step(report, "batch")["error"]["code"] == "RuntimeError"


@pytest.mark.parametrize("item", ITEMS)
def test_inline_config_is_selected_by_module(script: ModuleType, item: Any) -> None:
    config = script._load_config(item)

    assert config.common.enabled_items == (item,)
    assert script.build_parser().parse_args(["--item", item.value]).ip == "192.168.1.76"
    assert not hasattr(script.build_parser().parse_args(["--item", item.value]), "config")


def test_parser_requires_an_item(script: ModuleType) -> None:
    with pytest.raises(SystemExit):
        script.build_parser().parse_args([])


@pytest.mark.parametrize("item", ITEMS)
def test_main_refuses_without_the_matching_write_flag(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    item: Any,
) -> None:
    def fail_execute(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("execute must not be called before the flag check")

    monkeypatch.setattr(script, "execute", fail_execute)

    assert script.main(["--item", item.value]) == 2
    assert f"--allow-{item.value}-write" in capsys.readouterr().err


def test_main_rejects_the_other_items_write_flag(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_execute(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("execute must not be called before the flag check")

    monkeypatch.setattr(script, "execute", fail_execute)

    code = script.main(
        [
            "--item",
            "safe",
            "--allow-pwr-write",
            "--ack-platform-recovery",
            "--confirm-version",
            "5.6.14",
        ]
    )

    assert code == 2
    assert "--allow-safe-write" in capsys.readouterr().err


def test_main_refuses_without_recovery_ack(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_execute(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("execute must not be called before the flag check")

    monkeypatch.setattr(script, "execute", fail_execute)

    assert script.main(["--item", "safe", "--allow-safe-write"]) == 2
    assert "--ack-platform-recovery" in capsys.readouterr().err


def test_main_requires_the_confirmed_target_version(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_load(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("config must not be loaded before the confirmation check")

    monkeypatch.setattr(script, "_load_config", fail_load)

    code = script.main(["--item", "safe", "--allow-safe-write", "--ack-platform-recovery"])

    assert code == 2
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
    monkeypatch.setattr(script, "_load_config", lambda item: config)

    code = script.main(
        [
            "--item",
            "safe",
            "--confirm-version",
            "5.6.13",
            "--allow-safe-write",
            "--ack-platform-recovery",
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
    monkeypatch.setattr(script, "_load_config", lambda item: config)

    code = script.main(["--item", "pwr", "--preview-only", "--json"])

    assert code == 0
    assert captured["item"] is PWR
    assert captured["preview_only"] is True
    assert "allow_write" not in captured


def test_main_actual_passes_flags_and_a_cancellation_token(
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
    monkeypatch.setattr(script, "_load_config", lambda item: config)

    code = script.main(
        [
            "--item",
            "pwr",
            "--confirm-version",
            "5.6.11",
            "--allow-pwr-write",
            "--ack-platform-recovery",
            "--json",
        ]
    )

    assert code == 0
    assert captured["item"] is PWR
    assert captured["allow_write"] is True
    assert captured["ack_platform_recovery"] is True
    cancellation = captured["cancellation"]
    assert cancellation is not None
    assert cancellation.is_cancelled is False
