"""``scripts/hardware_studio_upgrade.py`` 的单元测试。

用内存假设备验证脚本的授权前置、只读预览、Studio 单模块收窄与退出码映射。
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import DeviceIdentityError
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.results import BatchResult, DeviceUpgradeResult
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_studio_upgrade.py"
IP = "192.168.1.76"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_studio_upgrade", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_studio_upgrade"] = module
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
    current: str = "2.7.1",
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


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def close(self) -> None:
        self.calls.append("close")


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
        self.sessions: list[FakeSession] = []

    def build_plan(self, session: FakeSession, request: Any) -> UpgradePlan:
        del request
        self.sessions.append(session)
        if self._error is not None:
            raise self._error
        assert self._plan is not None
        return self._plan


class FakeRunner:
    def __init__(self, result: BatchResult) -> None:
        self._result = result
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        *,
        ips: tuple[str, ...],
        config: Any,
        cancellation: Any = None,
        skip_controller_reboot: bool = False,
    ) -> BatchResult:
        self.calls.append(
            {
                "ips": ips,
                "config": config,
                "cancellation": cancellation,
                "skip_controller_reboot": skip_controller_reboot,
            }
        )
        return self._result


def _batch(state: DeviceState) -> BatchResult:
    return BatchResult(devices=(DeviceUpgradeResult(ip=IP, state=state),))


def _run(
    script: ModuleType,
    config: Any,
    *,
    plan: UpgradePlan | None = None,
    preflight_error: Exception | None = None,
    preview_only: bool = False,
    skip_controller_reboot: bool = False,
    result: BatchResult | None = None,
) -> tuple[dict[str, Any], FakeSession, FakeFactory, FakePreflight, FakeRunner]:
    session = FakeSession()
    factory = FakeFactory(session)
    preflight = FakePreflight(plan=plan, error=preflight_error)
    runner = FakeRunner(result or _batch(DeviceState.SUCCESS))
    report = script.execute(
        IP,
        config,
        preview_only=preview_only,
        skip_controller_reboot=skip_controller_reboot,
        factory=factory,
        preflight=preflight,
        upgrade_runner=runner,
    )
    return report, session, factory, preflight, runner


def test_studio_only_config_narrows_enabled_items_without_mutating(
    script: ModuleType,
    app_config: Any,
) -> None:
    narrowed = script.studio_only_config(app_config)

    assert narrowed.common.enabled_items == (UpgradeItemType.STUDIO,)
    assert narrowed.common.reboot_wait_s == app_config.common.reboot_wait_s
    assert narrowed.paths == app_config.paths
    assert narrowed.versions is app_config.versions
    assert len(app_config.common.enabled_items) == 6


def test_preview_only_reads_the_plan_and_never_runs_the_upgrade(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.studio_only_config(app_config)
    report, session, factory, preflight, runner = _run(
        script,
        config,
        plan=_plan(config),
        preview_only=True,
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is False
    assert report["plan"]["items"][0]["state"] == "READY"
    assert runner.calls == []
    assert factory.opened[0][0] == IP
    assert preflight.sessions == [session]
    assert session.calls == ["close"]


def test_skipped_studio_does_not_start_a_write(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.studio_only_config(app_config)
    report, session, _, _, runner = _run(
        script,
        config,
        plan=_plan(config, state=ModuleState.SKIPPED, current="2.8.2"),
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is False
    assert runner.calls == []
    assert session.calls == ["close"]
    assert any(step["name"] == "write-skipped" for step in report["steps"])


def test_ready_studio_runs_the_production_flow_with_a_studio_only_config(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.studio_only_config(app_config)
    report, session, _, _, runner = _run(
        script,
        config,
        plan=_plan(config),
        result=_batch(DeviceState.SUCCESS),
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is True
    assert report["duration_s"] >= 0
    assert len(runner.calls) == 1
    assert runner.calls[0]["ips"] == (IP,)
    assert runner.calls[0]["config"].common.enabled_items == (UpgradeItemType.STUDIO,)
    assert runner.calls[0]["skip_controller_reboot"] is False
    assert report["skip_controller_reboot"] is False
    assert session.calls == ["close"]


def test_skip_controller_reboot_is_forwarded_to_the_runner(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.studio_only_config(app_config)
    report, _, _, _, runner = _run(
        script,
        config,
        plan=_plan(config),
        skip_controller_reboot=True,
        result=_batch(DeviceState.SUCCESS),
    )

    assert report["exit_code"] == 0
    assert report["writes_performed"] is True
    assert report["skip_controller_reboot"] is True
    assert runner.calls[0]["skip_controller_reboot"] is True
    assert any(
        "controller reboot is skipped" in note.lower() for note in report["notes"]
    )


def test_human_output_prints_total_batch_and_device_durations(
    script: ModuleType,
    app_config: Any,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = script.studio_only_config(app_config)
    started = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)
    finished = started + timedelta(seconds=12.34)
    batch = BatchResult(
        devices=(
            DeviceUpgradeResult(
                ip=IP,
                state=DeviceState.SUCCESS,
                started_at=started,
                finished_at=finished,
            ),
        ),
        started_at=started,
        finished_at=finished,
    )
    report, _, _, _, _ = _run(script, config, plan=_plan(config), result=batch)

    script._print_human(report)
    output = capsys.readouterr().out
    assert "批次成功：True；取消：False；批次耗时：12.3s" in output
    assert f"{IP}: SUCCESS（设备耗时：12.3s）" in output
    assert "脚本总耗时：" in output


def test_failed_batch_maps_to_exit_one(script: ModuleType, app_config: Any) -> None:
    config = script.studio_only_config(app_config)
    report, _, _, _, _ = _run(
        script,
        config,
        plan=_plan(config),
        result=_batch(DeviceState.FAILED),
    )

    assert report["exit_code"] == 1
    assert report["writes_performed"] is True
    assert report["batch"]["succeeded"] is False


def test_plan_with_another_module_is_refused_before_writing(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.studio_only_config(app_config)
    report, _, _, _, runner = _run(
        script,
        config,
        plan=_plan(config, extra=True),
    )

    assert report["exit_code"] == 2
    assert report["writes_performed"] is False
    assert runner.calls == []
    assert any(step["name"] == "studio-only-plan" for step in report["steps"])


def test_preview_identity_block_maps_to_exit_one_without_writing(
    script: ModuleType,
    app_config: Any,
) -> None:
    config = script.studio_only_config(app_config)
    report, _, _, _, runner = _run(
        script,
        config,
        preflight_error=DeviceIdentityError(
            "controller SN does not identify a DG1000 controller",
            stage="identity",
        ),
    )

    assert report["exit_code"] == 1
    assert report["writes_performed"] is False
    assert runner.calls == []
    assert report["plan"] is None


def test_parser_defaults_point_at_the_h8_test_rig(script: ModuleType) -> None:
    args = script.build_parser().parse_args([])

    assert args.ip == "192.168.1.76"
    assert not hasattr(args, "config")
    assert args.preview_only is False
    assert args.allow_studio_write is False
    assert args.skip_controller_reboot is False


def test_main_refuses_to_write_without_the_explicit_flag(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_execute(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("execute must not be called before the flag check")

    monkeypatch.setattr(script, "execute", fail_execute)

    assert script.main(["--ip", IP]) == 2
    assert "--allow-studio-write" in capsys.readouterr().err


def test_main_requires_the_confirmed_target_version(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail_load(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise AssertionError("config must not be loaded before the confirmation check")

    monkeypatch.setattr(script, "_load_config", fail_load)

    assert script.main(["--ip", IP, "--allow-studio-write"]) == 2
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
            "--allow-studio-write",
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


def test_main_installs_with_a_matching_target_and_a_cancellation_token(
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
            "--allow-studio-write",
            "--json",
        ]
    )

    assert code == 0
    assert captured.get("preview_only") is not True
    assert captured["skip_controller_reboot"] is False
    cancellation = captured["cancellation"]
    assert cancellation is not None
    assert cancellation.is_cancelled is False


def test_main_forwards_skip_controller_reboot(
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
            "--allow-studio-write",
            "--skip-controller-reboot",
            "--json",
        ]
    )

    assert code == 0
    assert captured["skip_controller_reboot"] is True


def test_human_output_reports_skipped_controller_reboot(
    script: ModuleType,
    app_config: Any,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = script.studio_only_config(app_config)
    report, _, _, _, _ = _run(
        script,
        config,
        plan=_plan(config),
        skip_controller_reboot=True,
    )

    script._print_human(report)
    output = capsys.readouterr().out
    assert "控制器整机重启：跳过（--skip-controller-reboot）" in output
    assert "跳过控制器重启" in output
