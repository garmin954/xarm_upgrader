"""``scripts/hardware_servo_full_upgrade.py`` 的单元测试。

用内存假设备验证 H18 全轴脚本的计划契约、授权前置、生产批次接线与失败
语义；不连接真机。真机结果记录在 ``docs/HARDWARE_TESTS.md``。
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
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.results import (
    BatchResult,
    DeviceUpgradeResult,
    ModuleResult,
)
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_servo_full_upgrade.py"
IP = "192.168.1.76"
SERVO = UpgradeItemType.SERVO


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_servo_full_upgrade", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_servo_full_upgrade"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


def _device(axis_count: int = 7) -> DeviceInfo:
    return DeviceInfo(
        ip=IP,
        arm_sn="XS130510D43A04",
        arm_model=ArmModel.XS1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=Architecture.AARCH64,
        axis_count=axis_count,
        device_type=7,
    )


def _axes(version: str, *, count: int = 7, overrides: dict[int, str] | None = None):
    values = overrides or {}
    return tuple(
        AxisVersion(axis=index, version=Version.parse(values.get(index, version)))
        for index in range(1, count + 1)
    )


def _plan(
    config: Any,
    *,
    current: str = "5.0.18",
    state: ModuleState = ModuleState.READY,
    package: bool = True,
    extra: bool = False,
    bad_target: bool = False,
    axis_count: int = 7,
    plan_axis_count: int | None = None,
    axis_overrides: dict[int, str] | None = None,
) -> UpgradePlan:
    target = config.target_for(SERVO)
    if bad_target:
        target = Version.parse("5.0.17")
    axes = _axes(current, count=axis_count, overrides=axis_overrides)
    servo = UpgradeItem(
        item=SERVO,
        target_version=target,
        current_version=Version.parse(current),
        package=(
            Package(
                item=SERVO,
                version=target,
                path=Path("packages/driver/servo/xarm1305/ServoGD32F425App.bin"),
            )
            if package and state is ModuleState.READY
            else None
        ),
        state=state,
        axis_versions=axes,
    )
    items = [servo]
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
        device=_device(plan_axis_count or axis_count),
        items=tuple(items),
        versions=DeviceVersions(servo=axes),
        requires_reboot=state is ModuleState.READY,
    )


class FakeSession:
    def __init__(self, *, motor_enable_states: tuple[bool, ...] | None = None) -> None:
        self.closed = False
        self.motor_enable_states = motor_enable_states or (False,) * 7
        self.motor_enable_reads = 0

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        self.motor_enable_reads += 1
        return tuple(self.motor_enable_states)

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
                item=SERVO,
                state=module_state,
                target_version=config.target_for(SERVO),
                verified_version=(
                    config.target_for(SERVO) if module_state is ModuleState.VERIFIED else None
                ),
            ),
        ),
    )
    return BatchResult(devices=(device,), cancelled=cancelled)


def _run(
    script: ModuleType,
    config: Any,
    *,
    plan: UpgradePlan | None = None,
    preview_only: bool = False,
    allow_full_axis_write: bool = True,
    ack_platform_recovery: bool = True,
    result: BatchResult | None = None,
    runner: FakeRunner | None = None,
    session: FakeSession | None = None,
    preflight_error: Exception | None = None,
) -> tuple[dict[str, Any], FakeSession, FakeRunner]:
    fake_session = session or FakeSession()
    fake_runner = runner or FakeRunner(result or _batch(config))
    report = script.execute(
        IP,
        config,
        preview_only=preview_only,
        allow_full_axis_write=allow_full_axis_write,
        ack_platform_recovery=ack_platform_recovery,
        factory=FakeFactory(fake_session),
        preflight=FakePreflight(plan=plan, error=preflight_error),
        upgrade_runner=fake_runner,
    )
    return report, fake_session, fake_runner


def _step(report: dict[str, Any], name: str) -> dict[str, Any]:
    return next(step for step in report["steps"] if step["name"] == name)


def test_preview_ready_does_not_write(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, session, runner = _run(
        script,
        config,
        plan=_plan(config),
        preview_only=True,
        allow_full_axis_write=False,
        ack_platform_recovery=False,
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is False
    assert session.closed is True
    assert runner.calls == []
    assert _step(report, "servo-only-plan")["detail"]["axes_to_flash"] == [1, 2, 3, 4, 5, 6, 7]


def test_preview_ready_plan_lists_every_axis_even_when_some_match(
    script: ModuleType,
    app_config: Any,
) -> None:
    """生产行为不再跳过同版本轴：READY 时始终烧写 1..axis_count。"""
    config = script.servo_only_config(app_config)
    target = config.target_for(SERVO).normalized
    report, _, _ = _run(
        script,
        config,
        plan=_plan(config, axis_overrides={1: target, 3: target}),
        preview_only=True,
    )

    detail = _step(report, "servo-only-plan")["detail"]
    assert detail["axes_to_flash"] == [1, 2, 3, 4, 5, 6, 7]
    assert "axes_already_at_target" not in detail


def test_preview_reports_enabled_axes(script: ModuleType, app_config: Any) -> None:
    """预览显示哪些关节仍使能；真正的门禁在烧写器上传前。"""
    config = script.servo_only_config(app_config)
    session = FakeSession(motor_enable_states=(False, True, False, False, False, False, False))
    report, _, _ = _run(
        script,
        config,
        plan=_plan(config),
        preview_only=True,
        session=session,
    )

    detail = _step(report, "motor-enable-states")["detail"]
    assert detail["enabled_axes"] == [2]
    assert detail["all_disabled"] is False
    assert session.motor_enable_reads == 1


def test_preview_reports_all_axes_disabled(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, _, _ = _run(script, config, plan=_plan(config), preview_only=True)

    detail = _step(report, "motor-enable-states")["detail"]
    assert detail["enabled_axes"] == []
    assert detail["all_disabled"] is True


def test_preview_skipped_plan_reports_no_write(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    target = config.target_for(SERVO).normalized
    report, _, runner = _run(
        script,
        config,
        plan=_plan(config, current=target, state=ModuleState.SKIPPED, package=False),
        preview_only=True,
        allow_full_axis_write=False,
        ack_platform_recovery=False,
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is False
    assert runner.calls == []


def test_actual_run_calls_production_batch_once(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, session, runner = _run(script, config, plan=_plan(config))

    assert report["exit_code"] == 0
    assert report["writes_performed"] is True
    assert session.closed is True
    assert len(runner.calls) == 1
    assert runner.calls[0]["ips"] == (IP,)
    assert runner.calls[0]["config"].common.enabled_items == (SERVO,)
    assert report["batch"]["succeeded"] is True
    assert report["batch"]["devices"][0]["modules"][0]["state"] == ModuleState.VERIFIED.value


def test_actual_failure_returns_exit_one(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    result = _batch(config, device_state=DeviceState.FAILED, module_state=ModuleState.FAILED)
    report, _, _ = _run(script, config, plan=_plan(config), result=result)

    assert report["exit_code"] == 1
    assert report["writes_performed"] is True
    assert report["batch"]["succeeded"] is False


def test_cancelled_batch_returns_exit_one(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    result = _batch(config, cancelled=True)
    report, _, _ = _run(script, config, plan=_plan(config), result=result)

    assert report["exit_code"] == 1


def test_plan_with_another_module_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, _, runner = _run(script, config, plan=_plan(config, extra=True))

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert _step(report, "servo-only-plan")["error"]["code"] == "PLAN_NOT_SERVO_ONLY"


def test_plan_target_mismatch_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, _, runner = _run(script, config, plan=_plan(config, bad_target=True))

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert _step(report, "servo-only-plan")["error"]["code"] == "PLAN_TARGET_MISMATCH"


def test_ready_plan_without_package_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, _, runner = _run(script, config, plan=_plan(config, package=False))

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert _step(report, "servo-only-plan")["error"]["code"] == "PLAN_PACKAGE_MISSING"


def test_axis_count_mismatch_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, _, runner = _run(
        script,
        config,
        plan=_plan(config, axis_count=6, plan_axis_count=7),
    )

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert _step(report, "servo-only-plan")["error"]["code"] == "AXIS_COUNT_MISMATCH"


def test_missing_full_axis_authorization_is_refused(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.servo_only_config(app_config)
    report, _, runner = _run(
        script,
        config,
        plan=_plan(config),
        allow_full_axis_write=False,
    )

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert _step(report, "write-authorized")["error"]["code"] == "FULL_AXIS_WRITE_NOT_AUTHORIZED"


def test_missing_recovery_ack_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, _, runner = _run(
        script,
        config,
        plan=_plan(config),
        ack_platform_recovery=False,
    )

    assert report["exit_code"] == 2
    assert runner.calls == []
    assert (
        _step(report, "write-authorized")["error"]["code"] == "PLATFORM_RECOVERY_NOT_ACKNOWLEDGED"
    )


def test_preview_identity_error_maps_to_exit_one(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.servo_only_config(app_config)
    report, _, runner = _run(
        script,
        config,
        preflight_error=DeviceIdentityError(
            "controller SN does not identify a DG1000 controller",
            stage="identity",
        ),
    )

    assert report["exit_code"] == 1
    assert report["plan"] is None
    assert runner.calls == []


def test_runner_exception_maps_to_exit_one(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    runner = FakeRunner(_batch(config), error=RuntimeError("runner exploded"))
    report, _, _ = _run(script, config, plan=_plan(config), runner=runner)

    assert report["exit_code"] == 1
    assert report["batch"] is None
    assert _step(report, "batch")["error"]["code"] == "RuntimeError"


def test_parser_defaults_point_at_the_h18_rig(script: ModuleType) -> None:
    args = script.build_parser().parse_args([])

    assert args.ip == "192.168.1.76"
    assert not hasattr(args, "config")
    assert args.preview_only is False
    assert args.allow_full_axis_write is False
    assert args.ack_platform_recovery is False


def test_main_refuses_without_full_axis_authorization(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_execute(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("execute must not be called before the flag check")

    monkeypatch.setattr(script, "execute", fail_execute)

    assert script.main(["--ip", IP]) == 2
    assert "--allow-full-axis-write" in capsys.readouterr().err


def test_main_refuses_without_recovery_ack(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_execute(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("execute must not be called before the flag check")

    monkeypatch.setattr(script, "execute", fail_execute)

    assert script.main(["--ip", IP, "--allow-full-axis-write"]) == 2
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

    code = script.main(["--ip", IP, "--allow-full-axis-write", "--ack-platform-recovery"])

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
    monkeypatch.setattr(script, "_load_config", lambda: config)

    code = script.main(
        [
            "--ip",
            IP,
            "--confirm-version",
            "5.0.17",
            "--allow-full-axis-write",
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
    monkeypatch.setattr(script, "_load_config", lambda: config)

    code = script.main(["--ip", IP, "--preview-only", "--json"])

    assert code == 0
    assert captured["preview_only"] is True
    assert "allow_full_axis_write" not in captured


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
    monkeypatch.setattr(script, "_load_config", lambda: config)

    code = script.main(
        [
            "--ip",
            IP,
            "--confirm-version",
            "5.0.19",
            "--allow-full-axis-write",
            "--ack-platform-recovery",
            "--json",
        ]
    )

    assert code == 0
    assert captured["allow_full_axis_write"] is True
    assert captured["ack_platform_recovery"] is True
    cancellation = captured["cancellation"]
    assert cancellation is not None
    assert cancellation.is_cancelled is False


def test_main_preflight_co0_flag_sets_config(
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
            "--preview-only",
            "--allow-preflight-co0",
            "--json",
        ]
    )

    assert code == 0
    assert captured["config"].common.preflight_co0 is True
