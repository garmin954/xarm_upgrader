"""``scripts/hardware_smoke.py`` 的单元测试。

只验证报告结构与只读边界；不连接设备。真机结果必须按
``docs/HARDWARE_TESTS.md`` 单独记录。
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
from xarm_upgrader.domain.exceptions import ConnectionError as DeviceConnectionError
from xarm_upgrader.domain.exceptions import DeviceReadError
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_smoke.py"

IP = "192.168.1.76"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_smoke", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_smoke"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


def _device() -> DeviceInfo:
    return DeviceInfo(
        ip=IP,
        arm_sn="XS130512345678",
        arm_model=ArmModel.XS1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=Architecture.AARCH64,
        axis_count=7,
        device_type=7,
    )


def _versions() -> DeviceVersions:
    return DeviceVersions(
        firmware=Version.parse("2.8.2"),
        studio=Version.parse("2.8.2"),
        servo=(
            AxisVersion(axis=1, version=Version.parse("5.0.19")),
            AxisVersion(axis=2, version=Version.parse("5.0.19")),
        ),
        end_io=Version.parse("3.1.7"),
        safe=Version.parse("5.6.15"),
        pwr=Version.parse("5.6.11"),
    )


class FakeSession:
    """只实现读取接口；任何写接口被调用都直接失败。"""

    def __init__(
        self,
        *,
        connect_error: Exception | None = None,
        versions_error: Exception | None = None,
        strict_error: Exception | None = None,
    ) -> None:
        self.calls: list[str] = []
        self._connect_error = connect_error
        self._versions_error = versions_error
        self._strict_error = strict_error

    def connect(self, timeout_s: float) -> None:
        del timeout_s
        self.calls.append("connect")
        if self._connect_error is not None:
            raise self._connect_error

    def read_architecture(self) -> Architecture:
        self.calls.append("read_architecture")
        return Architecture.AARCH64

    def read_identity(self) -> DeviceInfo:
        self.calls.append("read_identity")
        return _device()

    def read_versions(self) -> DeviceVersions:
        self.calls.append("read_versions")
        if self._versions_error is not None:
            raise self._versions_error
        return _versions()

    def read_strict_versions(self) -> DeviceVersions:
        self.calls.append("read_strict_versions")
        if self._strict_error is not None:
            raise self._strict_error
        return _versions()

    def close(self) -> None:
        self.calls.append("close")

    def upload_file(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs
        raise AssertionError("hardware_smoke must not upload files")

    def execute_command(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs
        raise AssertionError("hardware_smoke must not execute commands")

    def reboot(self) -> None:
        raise AssertionError("hardware_smoke must not reboot")

    def wait_until_ready(self, timeout_s: float) -> bool:
        del timeout_s
        raise AssertionError("hardware_smoke must not wait for reboot")

    def acquire_upgrade_lock(self) -> None:
        raise AssertionError("hardware_smoke must not acquire the device lock")

    def release_upgrade_lock(self) -> None:
        raise AssertionError("hardware_smoke must not touch the device lock")


class FakeFactory:
    def __init__(self, session: Any) -> None:
        self._session = session
        self.opened: list[str] = []

    def open(self, ip: str, *, config: Any) -> Any:
        del config
        self.opened.append(ip)
        return self._session


def _probe(script: ModuleType, session: Any, config: Any, **kwargs: Any) -> dict[str, Any]:
    return script.probe(IP, config, factory=FakeFactory(session), **kwargs)


def test_probe_reads_only_and_in_order(script: ModuleType, app_config: Any) -> None:
    session = FakeSession()

    report = _probe(script, session, app_config)

    assert session.calls == [
        "connect",
        "read_architecture",
        "read_identity",
        "read_versions",
        "read_strict_versions",
        "close",
    ]
    assert report["writes_performed"] is False
    assert report["dependency_error"] is False
    assert script.exit_code(report) == 0


def test_probe_reports_identity_versions_and_axis_counts(
    script: ModuleType, app_config: Any
) -> None:
    report = _probe(script, FakeSession(), app_config)

    assert report["observed"]["identity"]["arm_sn"] == "XS130512345678"
    assert report["observed"]["identity"]["axis_count"] == 7
    assert report["observed"]["versions"]["firmware"]["normalized"] == "2.8.2"
    assert report["observed"]["versions"]["servo"][0]["axis"] == 1


def test_connect_failure_skips_dependent_reads_and_returns_one(
    script: ModuleType, app_config: Any
) -> None:
    session = FakeSession(connect_error=DeviceConnectionError("unreachable", stage="session"))

    report = _probe(script, session, app_config)

    assert session.calls == ["connect", "close"]
    skipped = [step for step in report["steps"] if step["skipped"]]
    assert [step["name"] for step in skipped] == [
        "read_architecture",
        "read_identity",
        "read_versions",
        "read_strict_versions",
    ]
    assert script.exit_code(report) == 1


def test_version_read_failure_returns_one(script: ModuleType, app_config: Any) -> None:
    session = FakeSession(versions_error=DeviceReadError("sdk failed", stage="versions"))

    report = _probe(script, session, app_config)

    assert script.exit_code(report) == 1
    failed = next(step for step in report["steps"] if step["name"] == "read_versions")
    assert failed["error"]["code"] == "DEVICE_READ_FAILED"


def test_strict_read_is_diagnostic_unless_requested(script: ModuleType, app_config: Any) -> None:
    session = FakeSession(strict_error=DeviceReadError("studio down", stage="versions"))

    report = _probe(script, session, app_config)

    assert script.exit_code(report) == 0
    assert script.exit_code(report, require_strict=True) == 1


def test_dependency_error_maps_to_exit_two(script: ModuleType, app_config: Any) -> None:
    session = FakeSession(connect_error=ModuleNotFoundError("No module named 'paramiko'"))

    report = _probe(script, session, app_config)

    assert report["dependency_error"] is True
    assert script.exit_code(report) == 2


def test_plan_is_optional_and_serialized(script: ModuleType, app_config: Any) -> None:
    plan = UpgradePlan(
        device=_device(),
        items=(
            UpgradeItem(
                item=UpgradeItemType.FIRMWARE,
                target_version=Version.parse("2.8.2"),
                current_version=Version.parse("2.7.110"),
                package=Package(
                    item=UpgradeItemType.FIRMWARE,
                    version=Version.parse("2.8.2"),
                    path=Path("packages/firmware/x.tar.gz"),
                    sha256="0" * 64,
                    size_bytes=10,
                ),
                state=ModuleState.READY,
            ),
        ),
        versions=_versions(),
        requires_reboot=True,
        notes=("note",),
    )

    report = _probe(
        script,
        FakeSession(),
        app_config,
        include_plan=True,
        plan_builder=lambda session, request: plan,
    )

    assert report["observed"]["plan"]["requires_reboot"] is True
    assert report["observed"]["plan"]["items"][0]["state"] == "READY"
    assert report["observed"]["plan"]["items"][0]["package"]["sha256"] == "0" * 64
    assert script.exit_code(report) == 0


def test_plan_failure_is_counted_when_requested(script: ModuleType, app_config: Any) -> None:
    def failing_builder(session: Any, request: Any) -> Any:
        del session, request
        raise DeviceReadError("bad identity", stage="identity")

    report = _probe(
        script,
        FakeSession(),
        app_config,
        include_plan=True,
        plan_builder=failing_builder,
    )

    assert script.exit_code(report) == 1


def test_main_wires_the_script_without_touching_a_device(
    script: ModuleType,
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession()
    monkeypatch.setattr(script, "XArmControllerFactory", lambda: FakeFactory(session))
    config = load_config(config_file)
    monkeypatch.setattr(script, "_load_config", lambda: config)

    assert script.main(["--ip", IP]) == 0
    assert session.calls[-1] == "close"
