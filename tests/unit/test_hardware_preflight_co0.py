"""``scripts/hardware_preflight_co0.py`` 的单元测试。

只验证 H44 探针的配置门禁、报告结构和对生产预检的调用；不连接真机。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import ConfigurationError, DeviceReadError
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_preflight_co0.py"
IP = "192.168.1.76"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_preflight_co0", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_preflight_co0"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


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


def _plan() -> UpgradePlan:
    return UpgradePlan(
        device=_device(),
        items=(
            UpgradeItem(
                item=UpgradeItemType.STUDIO,
                target_version=Version.parse("2.8.0"),
                current_version=Version.parse("2.8.2"),
                state=ModuleState.READY,
            ),
        ),
        versions=DeviceVersions(),
        requires_reboot=True,
        warnings=("preflight CO0 assist enabled",),
    )


class FakeSession:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeFactory:
    def __init__(self) -> None:
        self.session = FakeSession()

    def open(self, ip: str, *, config: AppConfig) -> FakeSession:
        del ip, config
        return self.session


class FakeBuilder:
    def __init__(self, plan: UpgradePlan | None = None, error: Exception | None = None) -> None:
        self._plan = plan
        self._error = error
        self.calls = 0

    def build_plan(self, session: Any, request: Any) -> UpgradePlan:
        del session, request
        self.calls += 1
        if self._error is not None:
            raise self._error
        assert self._plan is not None
        return self._plan


def _co0_config(config: AppConfig) -> AppConfig:
    from dataclasses import replace

    return replace(config, common=replace(config.common, preflight_co0=True))


def test_execute_requires_the_explicit_co0_switch(
    script: ModuleType, app_config: AppConfig
) -> None:
    with pytest.raises(ConfigurationError, match="preflight_co0"):
        script.execute(IP, app_config, factory=FakeFactory(), builder=FakeBuilder(_plan()))


def test_execute_reports_the_production_plan(script: ModuleType, app_config: AppConfig) -> None:
    factory = FakeFactory()
    builder = FakeBuilder(_plan())

    report = script.execute(
        IP,
        _co0_config(app_config),
        factory=factory,
        builder=builder,
    )

    assert report["preflight_co0"] is True
    assert report["writes_performed"] is False
    assert report["items"][0]["item"] == "studio"
    assert report["items"][0]["state"] == "READY"
    assert report["warnings"] == ["preflight CO0 assist enabled"]
    assert builder.calls == 1
    assert factory.session.closed is True


def test_execute_propagates_preflight_errors(script: ModuleType, app_config: AppConfig) -> None:
    factory = FakeFactory()

    with pytest.raises(DeviceReadError):
        script.execute(
            IP,
            _co0_config(app_config),
            factory=factory,
            builder=FakeBuilder(error=DeviceReadError("servo code 10", stage="sdk")),
        )

    assert factory.session.closed is True
