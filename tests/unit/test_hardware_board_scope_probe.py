"""``scripts/hardware_board_scope_probe.py`` 的单元测试。

用内存假设备验证 H25 探针：板号 8/12 在远端 I/O 之前被拒绝。真机结果
记录在 ``docs/HARDWARE_TESTS.md §3.29``。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.models.device import DeviceInfo

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_board_scope_probe.py"
IP = "192.168.1.76"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_board_scope_probe", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_board_scope_probe"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


def _config() -> Any:
    return SimpleNamespace(
        config_path=Path("upgrade_config.ini"),
        common=SimpleNamespace(
            connect_timeout_s=10.0,
            command_timeout_s=60.0,
        ),
    )


def _identity() -> DeviceInfo:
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


class FakeSession:
    def __init__(
        self,
        *,
        architecture: Architecture = Architecture.AARCH64,
        identity: DeviceInfo | None = None,
    ) -> None:
        self.architecture = architecture
        self.identity = identity or _identity()
        self.commands: list[str] = []
        self.uploads: list[tuple[str, str]] = []
        self.connected = False
        self.closed = False

    def connect(self, timeout_s: float) -> None:
        del timeout_s
        self.connected = True

    def close(self) -> None:
        self.closed = True

    def read_architecture(self) -> Architecture:
        return self.architecture

    def read_identity(self) -> DeviceInfo:
        return self.identity

    def execute_command(self, command: str, **kwargs: Any) -> Any:
        del kwargs
        self.commands.append(command)
        raise AssertionError(f"unexpected command: {command}")

    def upload_file(self, local_path: Path, remote_path: str, **kwargs: Any) -> None:
        del kwargs
        self.uploads.append((str(local_path), remote_path))
        raise AssertionError("unexpected upload")


class FakeFactory:
    def __init__(self, session: FakeSession) -> None:
        self.session = session

    def open(self, ip: str, *, config: Any) -> FakeSession:
        del ip, config
        return self.session


def _probe(script: ModuleType, session: FakeSession) -> dict[str, Any]:
    return script.probe(IP, _config(), session_factory=FakeFactory(session))


def test_happy_path_rejects_8_12_and_mixed_list(script: ModuleType) -> None:
    session = FakeSession()

    report = _probe(script, session)

    assert report["writes_performed"] is False
    assert script.exit_code(report) == 0
    assert session.commands == []
    assert session.uploads == []
    assert [case["board_ids"] for case in report["cases"]] == [[8], [12], [1, 8]]
    for case in report["cases"]:
        assert case["rejected"] is True
        assert case["no_remote_io"] is True
        assert case["failure_step"] == "check_boards"
        assert case["error_code"] == "FLASH_PROTOCOL_FAILED"
        assert "unsupported board ids" in case["reason"]
        assert case["boards_executed"] == 0


def test_probe_connects_reads_identity_and_closes(script: ModuleType) -> None:
    session = FakeSession()

    _probe(script, session)

    assert session.connected is True
    assert session.closed is True


def test_non_aarch64_is_blocked_before_any_case(script: ModuleType) -> None:
    session = FakeSession(architecture=Architecture.X86_64)

    report = _probe(script, session)

    assert script.exit_code(report) == 1
    assert report["cases"] == []
    assert "architecture-supported" in {step["name"] for step in report["steps"] if not step["ok"]}


def test_no_io_proxy_blocks_every_remote_action(script: ModuleType) -> None:
    proxy = script.NoIoSession(inner=object())

    with pytest.raises(RuntimeError):
        proxy.execute_command("true", timeout_s=1.0)
    with pytest.raises(RuntimeError):
        proxy.upload_file(Path("local.bin"), "/tmp/remote.bin", timeout_s=1.0)
    with pytest.raises(RuntimeError):
        proxy.read_motor_enable_states()

    assert proxy.commands == ["true"]
    assert proxy.uploads == [("local.bin", "/tmp/remote.bin")]
    assert proxy.motor_reads == 1


def test_main_requires_explicit_authorisation() -> None:
    module = _load_script()

    assert module.main(["--ip", IP]) == 2
