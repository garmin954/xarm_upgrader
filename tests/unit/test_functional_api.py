"""函数式 Python API ``run_upgrade()`` 的返回契约测试。

不连接真实设备：替换进程内构造的 ``XarmUpgrader``，只验证目标来源与返回的
每台设备 dict 列表。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import pytest

from tests.support import BASE_CONFIG
from xarm_upgrader import ArmModel, DeviceState, run_upgrade
from xarm_upgrader.api import run_upgrade as api_run_upgrade
from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.results import BatchResult, DeviceUpgradeResult


class FakeUpgrader:
    """记录构造参数与 run() 取消令牌，返回预置批次结果。"""

    instances: ClassVar[list[FakeUpgrader]] = []
    batch = BatchResult(
        devices=(
            DeviceUpgradeResult(
                ip="192.168.1.101",
                state=DeviceState.SUCCESS,
                arm_sn="XS130512345678",
                arm_model=ArmModel.XS1305,
                xarm_type="xarm5",
                controller_sn="DG100022050L01",
            ),
        )
    )

    def __init__(
        self,
        ips: Any = None,
        config: Any = None,
        log: Any = None,
        ip_file: Any = None,
        *,
        project_root: Any = None,
    ) -> None:
        self.ips = ips
        self.config = config
        self.log = log
        self.ip_file = ip_file
        self.project_root = project_root
        self.cancellations: list[Any] = []
        FakeUpgrader.instances.append(self)

    def run(self, ips: Any = None, *, cancellation: Any = None) -> BatchResult:
        del ips
        self.cancellations.append(cancellation)
        return FakeUpgrader.batch


@pytest.fixture
def fake_upgrader(monkeypatch: pytest.MonkeyPatch) -> type[FakeUpgrader]:
    FakeUpgrader.instances = []
    monkeypatch.setattr("xarm_upgrader.api.XarmUpgrader", FakeUpgrader)
    return FakeUpgrader


def _config_file(tmp_path: Path) -> Path:
    path = tmp_path / "upgrade_config.ini"
    path.write_text(BASE_CONFIG, encoding="utf-8")
    return path


def test_run_upgrade_returns_per_device_dict_list(
    tmp_path: Path,
    fake_upgrader: type[FakeUpgrader],
) -> None:
    config_path = _config_file(tmp_path)

    records = run_upgrade(config_path, ip="192.168.1.101")

    assert api_run_upgrade is run_upgrade
    assert isinstance(records, list)
    assert len(records) == 1
    assert records[0]["ip"] == "192.168.1.101"
    assert records[0]["arm_sn"] == "XS130512345678"
    assert records[0]["arm_model"] == "XS1305"
    assert records[0]["xarm_type"] == "xarm5"
    assert records[0]["controller_sn"] == "DG100022050L01"
    assert "controller_model" not in records[0]
    assert "device_type" not in records[0]
    instance = fake_upgrader.instances[0]
    assert instance.ips == ("192.168.1.101",)
    assert isinstance(instance.config, AppConfig)


def test_run_upgrade_without_targets_uses_configured_default_ip_file(
    tmp_path: Path,
    fake_upgrader: type[FakeUpgrader],
) -> None:
    config_path = _config_file(tmp_path)

    run_upgrade(config_path)

    instance = fake_upgrader.instances[0]
    assert instance.ips is None
    assert instance.ip_file is not None
    assert Path(instance.ip_file).name == "ips.txt"


def test_run_upgrade_forwards_ip_file_log_and_cancellation(
    tmp_path: Path,
    fake_upgrader: type[FakeUpgrader],
) -> None:
    config_path = _config_file(tmp_path)
    token = CancellationToken()

    run_upgrade(
        config_path,
        ip_file="targets.txt",
        log="log",
        cancellation=token,
    )

    instance = fake_upgrader.instances[0]
    assert instance.ips is None
    assert Path(instance.ip_file) == Path("targets.txt")
    assert instance.log == "log"
    assert instance.cancellations == [token]
