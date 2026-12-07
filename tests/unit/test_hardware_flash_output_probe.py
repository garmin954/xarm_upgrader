"""``scripts/hardware_flash_output_probe.py`` 的单元测试。

用内存假设备验证 H21 探针的编排与安全边界；不连接真机。真机结果记录在
``docs/HARDWARE_TESTS.md §3.27``。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import DeviceInfo

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_flash_output_probe.py"
IP = "192.168.1.76"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hardware_flash_output_probe", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hardware_flash_output_probe"] = module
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


FALSE_OUTPUT = RemoteCommandResult(
    0,
    stdout="PROBE_RET: False\n",
    stderr=(
        "ERROR:flash:servoids is empty\n"
        "INFO:flash:[JointUpgrade] joint upgrade thread over\n"
        "INFO:flash:[JointUpgrade] ALL_SUCCEED_FLAG:F\n"
    ),
)


class FakeSession:
    """记录远端命令；只允许本探针应有的两类命令。"""

    def __init__(
        self,
        *,
        probe_result: RemoteCommandResult = FALSE_OUTPUT,
        tool_present: bool = True,
        architecture: Architecture = Architecture.AARCH64,
        identity: DeviceInfo | None = None,
    ) -> None:
        self.probe_result = probe_result
        self.tool_present = tool_present
        self.architecture = architecture
        self.identity = identity or _identity()
        self.commands: list[tuple[str, bool]] = []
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

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        del timeout_s
        self.commands.append((command, sudo))
        if "test -f " in command:
            output = "present\n" if self.tool_present else "absent\n"
            return RemoteCommandResult(0, stdout=output)
        return self.probe_result


class FakeFactory:
    def __init__(self, session: FakeSession) -> None:
        self.session = session

    def open(self, ip: str, *, config: Any) -> FakeSession:
        del ip, config
        return self.session


def _probe(script: ModuleType, session: FakeSession) -> dict[str, Any]:
    return script.probe(IP, _config(), session_factory=FakeFactory(session))


def test_happy_path_judges_exit_zero_false_flag_as_failure(script: ModuleType) -> None:
    session = FakeSession()

    report = _probe(script, session)

    assert report["writes_performed"] is False
    assert report["probe_output"] is not None
    assert report["probe_output"]["exit_status"] == 0
    assert report["probe_output"]["flag"] == "F"
    assert report["probe_output"]["judged_succeeded"] is False
    assert script.exit_code(report) == 0
    assert session.connected is True
    assert session.closed is True


def test_probe_only_runs_tool_check_and_real_flash_py(script: ModuleType) -> None:
    """安全边界：不出现 kill/rmmod/insmod/chmod/烧写/重启命令。"""
    session = FakeSession()

    _probe(script, session)

    commands = [command for command, _ in session.commands]
    assert len(commands) == 2
    assert commands[0].startswith("test -f ")
    assert commands[1].startswith("cd /home/uf/joint_lite6_flash_tool && python3 -c ")
    assert all(sudo is False for _, sudo in session.commands)
    joined = " ".join(commands)
    for forbidden in ("kill ", "rmmod", "insmod", "chmod", "flash.py 6", "reboot"):
        assert forbidden not in joined


def test_probe_command_uses_empty_servo_list(script: ModuleType) -> None:
    command = script.build_probe_command(6)

    assert "flash_joint_firmware(6, [])" in command
    assert "logging.basicConfig(level=logging.INFO)" in command
    assert "PROBE_RET:" in command


def test_unexpected_true_flag_fails_the_check(script: ModuleType) -> None:
    session = FakeSession(
        probe_result=RemoteCommandResult(
            0,
            stderr="INFO:flash:[JointUpgrade] ALL_SUCCEED_FLAG:T\n",
        )
    )

    report = _probe(script, session)

    assert script.exit_code(report) == 1
    failed = {step["name"] for step in report["steps"] if not step["ok"]}
    assert "flag-is-false" in failed


def test_nonzero_exit_is_reported(script: ModuleType) -> None:
    session = FakeSession(
        probe_result=RemoteCommandResult(
            3,
            stderr="INFO:flash:[JointUpgrade] ALL_SUCCEED_FLAG:F\n",
        )
    )

    report = _probe(script, session)

    assert script.exit_code(report) == 1
    failed = {step["name"] for step in report["steps"] if not step["ok"]}
    assert "exit-status-zero" in failed
    assert "judged-as-failure" not in failed


def test_missing_tool_is_blocked_without_running_flash_py(script: ModuleType) -> None:
    session = FakeSession(tool_present=False)

    report = _probe(script, session)

    assert script.exit_code(report) == 1
    assert len(session.commands) == 1
    assert "flash-tool-present" in {step["name"] for step in report["steps"] if not step["ok"]}


def test_non_aarch64_is_blocked(script: ModuleType) -> None:
    session = FakeSession(architecture=Architecture.X86_64)

    report = _probe(script, session)

    assert script.exit_code(report) == 1
    assert session.commands == []
    assert "architecture-supported" in {step["name"] for step in report["steps"] if not step["ok"]}


def test_main_requires_explicit_authorisation() -> None:
    module = _load_script()

    assert module.main(["--ip", IP]) == 2
