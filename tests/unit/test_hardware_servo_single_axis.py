"""``scripts/hardware_servo_single_axis.py`` 的单元测试。

用内存假设备、假烧写引擎与假重启服务验证 H18 单轴脚本的计划契约、授权
前置、单板烧写顺序、失败停止与重启后复检；不连接真机。真机结果记录在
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
from xarm_upgrader.application.reboot_service import RebootOutcome
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import DeviceIdentityError, DeviceReadError
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.drivers.flash_tool import (
    BoardFlashResult,
    FlagState,
    FlashSession,
)

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_servo_single_axis.py"
IP = "192.168.1.76"
SERVO = UpgradeItemType.SERVO


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_servo_single_axis", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_servo_single_axis"] = module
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


def _axes(version: str, *, axis_count: int = 7, overrides: dict[int, str] | None = None):
    values = overrides or {}
    return tuple(
        AxisVersion(axis=index, version=Version.parse(values.get(index, version)))
        for index in range(1, axis_count + 1)
    )


def _plan(
    config: Any,
    *,
    current: str = "5.0.18",
    axis_overrides: dict[int, str] | None = None,
    state: ModuleState = ModuleState.READY,
    package: bool = True,
    extra: bool = False,
    bad_target: bool = False,
) -> UpgradePlan:
    target = config.target_for(SERVO)
    if bad_target:
        target = Version.parse("5.0.17")
    axes = _axes(current, overrides=axis_overrides)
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
        device=_device(),
        items=tuple(items),
        versions=DeviceVersions(servo=axes),
        requires_reboot=state is ModuleState.READY,
    )


class FakeSession:
    def __init__(
        self,
        versions: DeviceVersions | None = None,
        *,
        motor_enable_states: tuple[bool, ...] | None = None,
    ) -> None:
        self.versions = versions or DeviceVersions(servo=_axes("5.0.18"))
        self.lock_acquired = False
        self.closed = False
        self.read_versions_calls = 0
        self.read_error: Exception | None = None
        self.motor_enable_states = motor_enable_states or (False,) * 7

    def acquire_upgrade_lock(self) -> None:
        self.lock_acquired = True

    def close(self) -> None:
        self.closed = True

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        return tuple(self.motor_enable_states)

    def read_versions(self) -> DeviceVersions:
        self.read_versions_calls += 1
        if self.read_error is not None:
            raise self.read_error
        return self.versions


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
        return LocalResourceReport(
            checked=(Path("tools/arm_tool.tar.gz"),),
            warnings=(),
        )

    def build_plan(self, session: FakeSession, request: Any) -> UpgradePlan:
        del session, request
        if self._error is not None:
            raise self._error
        assert self._plan is not None
        return self._plan


class FakeFlashTool:
    def __init__(
        self,
        *,
        succeeded: bool = True,
        error: Exception | None = None,
    ) -> None:
        self._succeeded = succeeded
        self._error = error
        self.calls: list[dict[str, Any]] = []

    def flash(self, device: Any, context: Any, boards: list[Any]) -> FlashSession:
        self.calls.append({"device": device, "context": context, "boards": boards})
        if self._error is not None:
            raise self._error
        return FlashSession(
            boards=tuple(
                BoardFlashResult(
                    board_id=board.board_id,
                    item=board.item,
                    succeeded=self._succeeded,
                    exit_status=0 if self._succeeded else 1,
                    flag=FlagState.TRUE if self._succeeded else FlagState.FALSE,
                    failure_step=None if self._succeeded else "flash",
                    reason=None if self._succeeded else "flash failed",
                )
                for board in boards
            )
        )


class FakeReboot:
    def __init__(
        self,
        *,
        ready: bool = True,
        on_call: Any = None,
        error: Exception | None = None,
    ) -> None:
        self._ready = ready
        self._on_call = on_call
        self._error = error
        self.calls: list[dict[str, Any]] = []

    def reboot_once_and_wait(
        self,
        session: FakeSession,
        *,
        timeout_s: float,
        cancellation: Any = None,
    ) -> RebootOutcome:
        self.calls.append(
            {"session": session, "timeout_s": timeout_s, "cancellation": cancellation}
        )
        if self._on_call is not None:
            self._on_call(session)
        if self._error is not None:
            raise self._error
        return RebootOutcome(
            attempted=True,
            ready=self._ready,
            waited_s=0.5,
            reason=None if self._ready else "device did not become reachable",
        )


def _run(
    script: ModuleType,
    config: Any,
    *,
    axis: int = 1,
    plan: UpgradePlan | None = None,
    preview_only: bool = False,
    allow_servo_write: bool = True,
    ack_platform_recovery: bool = True,
    session: FakeSession | None = None,
    flash_tool: FakeFlashTool | None = None,
    reboot: FakeReboot | None = None,
    preflight_error: Exception | None = None,
) -> tuple[dict[str, Any], FakeSession, FakeFlashTool, FakeReboot]:
    fake_session = session or FakeSession()
    tool = flash_tool or FakeFlashTool()
    reboot_service = reboot or FakeReboot()
    report = script.execute(
        IP,
        config,
        axis=axis,
        preview_only=preview_only,
        allow_servo_write=allow_servo_write,
        ack_platform_recovery=ack_platform_recovery,
        factory=FakeFactory(fake_session),
        preflight=FakePreflight(plan=plan, error=preflight_error),
        flash_tool=tool,
        reboot=reboot_service,
    )
    return report, fake_session, tool, reboot_service


def _step(report: dict[str, Any], name: str) -> dict[str, Any]:
    return next(step for step in report["steps"] if step["name"] == name)


def test_preview_ready_does_not_lock_or_flash(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, session, tool, reboot = _run(
        script,
        config,
        plan=_plan(config),
        preview_only=True,
        allow_servo_write=False,
        ack_platform_recovery=False,
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is False
    assert session.lock_acquired is False
    assert session.closed is True
    assert tool.calls == []
    assert reboot.calls == []


def test_preview_reports_enabled_axes(script: ModuleType, app_config: Any) -> None:
    """预览显示哪些关节仍使能；真正的门禁在烧写器上传前。"""
    config = script.servo_only_config(app_config)
    session = FakeSession(motor_enable_states=(True, False, False, False, False, False, False))
    report, _, _, _ = _run(
        script,
        config,
        plan=_plan(config),
        preview_only=True,
        allow_servo_write=False,
        ack_platform_recovery=False,
        session=session,
    )

    detail = _step(report, "motor-enable-states")["detail"]
    assert detail["enabled_axes"] == [1]
    assert detail["all_disabled"] is False


def test_preview_skipped_plan_reports_no_write(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    target = config.target_for(SERVO).normalized
    report, session, tool, _ = _run(
        script,
        config,
        plan=_plan(config, current=target, state=ModuleState.SKIPPED, package=False),
        preview_only=True,
        allow_servo_write=False,
        ack_platform_recovery=False,
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is False
    assert session.lock_acquired is False
    assert tool.calls == []


def test_preview_identity_error_maps_to_exit_one(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.servo_only_config(app_config)
    report, _, tool, _ = _run(
        script,
        config,
        preflight_error=DeviceIdentityError(
            "controller SN does not identify a DG1000 controller",
            stage="identity",
        ),
    )

    assert report["exit_code"] == 1
    assert report["plan"] is None
    assert tool.calls == []


def test_plan_with_another_module_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, session, tool, _ = _run(script, config, plan=_plan(config, extra=True))

    assert report["exit_code"] == 2
    assert session.lock_acquired is False
    assert tool.calls == []
    assert _step(report, "servo-only-plan")["error"]["code"] == "PLAN_NOT_SERVO_ONLY"


def test_plan_target_mismatch_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, session, tool, _ = _run(script, config, plan=_plan(config, bad_target=True))

    assert report["exit_code"] == 2
    assert session.lock_acquired is False
    assert tool.calls == []
    assert _step(report, "servo-only-plan")["error"]["code"] == "PLAN_TARGET_MISMATCH"


def test_axis_out_of_range_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, session, tool, _ = _run(script, config, plan=_plan(config), axis=8)

    assert report["exit_code"] == 2
    assert session.lock_acquired is False
    assert tool.calls == []
    assert _step(report, "servo-only-plan")["error"]["code"] == "AXIS_OUT_OF_RANGE"


def test_axis_already_at_target_skips_write(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    target = config.target_for(SERVO).normalized
    report, session, tool, _ = _run(
        script,
        config,
        plan=_plan(config, axis_overrides={1: target}),
        axis=1,
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is False
    assert session.lock_acquired is False
    assert tool.calls == []
    assert _step(report, "write-skipped")["ok"] is True


def test_ready_plan_without_package_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, session, tool, _ = _run(script, config, plan=_plan(config, package=False))

    assert report["exit_code"] == 2
    assert session.lock_acquired is False
    assert tool.calls == []
    assert _step(report, "servo-only-plan")["error"]["code"] == "PLAN_PACKAGE_MISSING"


def test_missing_write_authorization_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, session, tool, _ = _run(
        script,
        config,
        plan=_plan(config),
        allow_servo_write=False,
    )

    assert report["exit_code"] == 2
    assert session.lock_acquired is False
    assert tool.calls == []
    assert _step(report, "write-authorized")["error"]["code"] == "SERVO_WRITE_NOT_AUTHORIZED"


def test_missing_recovery_ack_is_refused(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, session, tool, _ = _run(
        script,
        config,
        plan=_plan(config),
        ack_platform_recovery=False,
    )

    assert report["exit_code"] == 2
    assert session.lock_acquired is False
    assert tool.calls == []
    assert (
        _step(report, "write-authorized")["error"]["code"] == "PLATFORM_RECOVERY_NOT_ACKNOWLEDGED"
    )


def test_single_axis_flash_success_reboots_once_and_verifies(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.servo_only_config(app_config)
    target = config.target_for(SERVO).normalized
    session = FakeSession()

    def update_versions(fake_session: FakeSession) -> None:
        fake_session.versions = DeviceVersions(
            servo=_axes("5.0.18", overrides={1: target}),
        )

    reboot = FakeReboot(on_call=update_versions)
    report, session, tool, reboot = _run(
        script,
        config,
        plan=_plan(config),
        session=session,
        reboot=reboot,
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is True
    assert session.lock_acquired is True
    assert session.closed is True
    assert len(tool.calls) == 1
    boards = tool.calls[0]["boards"]
    assert [board.board_id for board in boards] == [1]
    assert tool.calls[0]["context"].target_version.same_as(config.target_for(SERVO))
    assert len(reboot.calls) == 1
    assert report["verification"]["axis"] == 1
    assert report["verification"]["axis_matches_target"] is True
    assert report["verification"]["other_axes_unchanged"] is True
    assert _step(report, "verify-axis")["ok"] is True


def test_flash_failure_stops_without_reboot(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    tool = FakeFlashTool(succeeded=False)
    report, session, tool, reboot = _run(
        script,
        config,
        plan=_plan(config),
        flash_tool=tool,
    )

    assert report["exit_code"] == 1
    assert session.lock_acquired is True
    assert session.closed is True
    assert len(tool.calls) == 1
    assert reboot.calls == []
    assert session.read_versions_calls == 0
    assert report["flash"]["succeeded"] is False


def test_flash_exception_stops_without_reboot(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    tool = FakeFlashTool(error=RuntimeError("flash tool exploded"))
    report, session, _, reboot = _run(
        script,
        config,
        plan=_plan(config),
        flash_tool=tool,
    )

    assert report["exit_code"] == 1
    assert session.closed is True
    assert reboot.calls == []
    assert report["flash"] is None


def test_reboot_failure_stops_without_verification(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.servo_only_config(app_config)
    report, session, _, reboot = _run(
        script,
        config,
        plan=_plan(config),
        reboot=FakeReboot(ready=False),
    )

    assert report["exit_code"] == 1
    assert len(reboot.calls) == 1
    assert session.read_versions_calls == 0
    assert report["verification"] is None


def test_post_reboot_axis_mismatch_fails(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    report, _, _, _ = _run(
        script,
        config,
        plan=_plan(config),
        reboot=FakeReboot(),
    )

    assert report["exit_code"] == 1
    assert _step(report, "verify-axis")["ok"] is False
    assert report["verification"]["axis_matches_target"] is False
    assert report["verification"]["other_axes_unchanged"] is True


def test_another_axis_changed_fails(script: ModuleType, app_config: Any) -> None:
    config = script.servo_only_config(app_config)
    target = config.target_for(SERVO).normalized

    def update_versions(fake_session: FakeSession) -> None:
        fake_session.versions = DeviceVersions(
            servo=_axes("5.0.18", overrides={1: target, 2: target}),
        )

    report, _, _, _ = _run(
        script,
        config,
        plan=_plan(config),
        reboot=FakeReboot(on_call=update_versions),
    )

    assert report["exit_code"] == 1
    assert report["verification"]["axis_matches_target"] is True
    assert report["verification"]["other_axes_unchanged"] is False


def test_read_versions_failure_after_reboot_fails(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.servo_only_config(app_config)
    session = FakeSession()
    session.read_error = DeviceReadError("servo version read failed", stage="servo")

    report, _, _, _ = _run(
        script,
        config,
        plan=_plan(config),
        session=session,
        reboot=FakeReboot(),
    )

    assert report["exit_code"] == 1
    assert report["verification"] is None
    assert _step(report, "verify-axis")["error"]["code"] == "DEVICE_READ_FAILED"


def test_parser_defaults_point_at_the_h18_rig(script: ModuleType) -> None:
    args = script.build_parser().parse_args([])

    assert args.ip == "192.168.1.76"
    assert not hasattr(args, "config")
    assert args.axis == 1
    assert args.preview_only is False
    assert args.allow_servo_write is False
    assert args.ack_platform_recovery is False


def test_main_refuses_without_write_authorization(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_execute(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("execute must not be called before the flag check")

    monkeypatch.setattr(script, "execute", fail_execute)

    assert script.main(["--ip", IP]) == 2
    assert "--allow-servo-write" in capsys.readouterr().err


def test_main_refuses_without_recovery_ack(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_execute(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("execute must not be called before the flag check")

    monkeypatch.setattr(script, "execute", fail_execute)

    assert script.main(["--ip", IP, "--allow-servo-write"]) == 2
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

    code = script.main(["--ip", IP, "--allow-servo-write", "--ack-platform-recovery"])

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
            "--allow-servo-write",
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

    code = script.main(["--ip", IP, "--preview-only", "--axis", "2", "--json"])

    assert code == 0
    assert captured["preview_only"] is True
    assert captured["axis"] == 2
    assert "allow_servo_write" not in captured


def test_main_actual_passes_axis_flags_and_a_cancellation_token(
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
            "--axis",
            "2",
            "--confirm-version",
            "5.0.19",
            "--allow-servo-write",
            "--ack-platform-recovery",
            "--json",
        ]
    )

    assert code == 0
    assert captured["axis"] == 2
    assert captured["allow_servo_write"] is True
    assert captured["ack_platform_recovery"] is True
    cancellation = captured["cancellation"]
    assert cancellation is not None
    assert cancellation.is_cancelled is False
