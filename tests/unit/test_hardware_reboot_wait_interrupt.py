"""``scripts/hardware_reboot_wait_interrupt.py`` 的离线测试。

全部使用假会话、假时钟和假端口探测：不连接设备、不重启、不执行 sudo。
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from xarm_upgrader.application.reboot_service import RebootService
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.exceptions import ConnectionError as DeviceConnectionError
from xarm_upgrader.domain.exceptions import DeviceReadError, RemoteCommandError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.probes.runner import BOOT_ID_COMMAND

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_reboot_wait_interrupt.py"


def _load_script() -> types.ModuleType:
    """按文件路径加载诊断脚本，避免 scripts 变成包。"""
    spec = importlib.util.spec_from_file_location("h28_probe", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["h28_probe"] = module
    spec.loader.exec_module(module)
    return module


h28 = _load_script()


class FakeSession:
    """记录重启/命令调用，并返回预设证据的假设备会话。"""

    def __init__(
        self,
        *,
        boot_id: str = "a" * 32,
        boot_ids: list[str] | None = None,
        auth_count: int = 3,
        states: tuple[bool, ...] = (False, False, False),
        architecture: Architecture = Architecture.AARCH64,
        ready: bool = True,
    ) -> None:
        self.ip = "192.168.1.76"
        self.boot_id = boot_id
        self.boot_ids = [boot_id] if boot_ids is None else boot_ids
        self.auth_count = auth_count
        self.states = states
        self.architecture = architecture
        self.ready = ready
        self.connect_calls = 0
        self.reboot_calls = 0
        self.wait_calls: list[float] = []
        self.commands: list[tuple[str, bool]] = []
        self.closed = False

    def connect(self, timeout_s: float) -> None:
        self.connect_calls += 1

    def reboot(self) -> None:
        self.reboot_calls += 1

    def wait_until_ready(self, timeout_s: float) -> bool:
        self.wait_calls.append(timeout_s)
        return self.ready

    def read_architecture(self) -> Architecture:
        return self.architecture

    def read_identity(self) -> Any:
        return types.SimpleNamespace(ip=self.ip, arm_sn="SN-TEST")

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        return self.states

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        del timeout_s
        self.commands.append((command, sudo))
        if command == BOOT_ID_COMMAND:
            return RemoteCommandResult(exit_status=0, stdout=self.boot_id + "\n", stderr="")
        if "journalctl" in command:
            lines = "\n".join(f" 0 {boot_id} Wed 2026-12-07" for boot_id in self.boot_ids)
            return RemoteCommandResult(exit_status=0, stdout=lines + "\n", stderr="")
        if "auth.log" in command:
            return RemoteCommandResult(
                exit_status=0,
                stdout=f"{self.auth_count}\n",
                stderr="",
            )
        return RemoteCommandResult(exit_status=0, stdout="", stderr="")

    def close(self) -> None:
        self.closed = True


class FakeFactory:
    """按顺序返回预先准备的会话。"""

    def __init__(self, sessions: list[FakeSession]) -> None:
        self._sessions = list(sessions)
        self.opened: list[FakeSession] = []

    def open(self, ip: str, *, config: Any) -> FakeSession:
        del ip, config
        session = self._sessions.pop(0)
        self.opened.append(session)
        return session


@pytest.fixture
def config(tmp_path: Path) -> Any:
    """使用仓库示例配置，避免测试依赖真实设备。"""
    source = Path(__file__).resolve().parents[2] / "upgrade_config.ini"
    target = tmp_path / "upgrade_config.ini"
    target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    return load_config(target)


def _success_kwargs() -> dict[str, Any]:
    return {
        "before_boot_id": "a" * 32,
        "after_boot_id": "b" * 32,
        "before_boot_ids": ["a" * 32],
        "after_boot_ids": ["a" * 32, "b" * 32],
        "auth_before": 3,
        "auth_after": 4,
        "outcome": {"attempted": True, "ready": False},
        "reboot_calls": 1,
        "wait_calls": 1,
        "controller_went_down": True,
        "recovery_ready": True,
    }


def test_evaluate_result_accepts_single_reboot() -> None:
    """一次重启、等待失败、journal 显示只增加一次启动 → 通过。"""
    checks = h28.evaluate_result(**_success_kwargs())

    assert checks["succeeded"] is True
    assert checks["device_reported_one_new_boot"] is True
    assert checks["exactly_one_reboot"] is True
    assert checks["reboot_command_sent_once"] is True


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("reboot_calls", 2),
        ("outcome", {"attempted": True, "ready": True}),
        ("after_boot_id", "a" * 32),
        ("controller_went_down", False),
        ("recovery_ready", False),
    ],
)
def test_evaluate_result_rejects_each_failure(field: str, value: Any) -> None:
    """任一判据不满足都必须判失败。"""
    kwargs = _success_kwargs()
    kwargs[field] = value

    assert h28.evaluate_result(**kwargs)["succeeded"] is False


def test_evaluate_result_ignores_unreliable_auth_log_when_journal_is_available() -> None:
    """实机确认：关机时 auth.log 可能丢失 sudo reboot 记录，不能用它否定重启。"""
    kwargs = _success_kwargs()
    kwargs["auth_after"] = 3  # 记录未落盘

    checks = h28.evaluate_result(**kwargs)

    assert checks["device_reported_one_new_boot"] is True
    assert checks["succeeded"] is True


def test_evaluate_result_uses_auth_log_when_journal_is_unavailable() -> None:
    """journal 不可用时，才用 auth.log 作为后备证据。"""
    kwargs = _success_kwargs()
    kwargs["before_boot_ids"] = None
    kwargs["after_boot_ids"] = None

    assert h28.evaluate_result(**kwargs)["succeeded"] is True

    kwargs["auth_after"] = 5
    assert h28.evaluate_result(**kwargs)["succeeded"] is False


def test_evaluate_result_rejects_two_new_boots() -> None:
    """设备侧出现两次新启动说明发生了重复重启 → 失败。"""
    kwargs = _success_kwargs()
    kwargs["after_boot_ids"] = ["a" * 32, "b" * 32, "c" * 32]

    checks = h28.evaluate_result(**kwargs)

    assert checks["device_reported_one_new_boot"] is False
    assert checks["succeeded"] is False


def test_evaluate_result_requires_at_least_one_device_count_source() -> None:
    """两种设备侧重启计数都不可用时，不能只凭客户端计数判通过。"""
    kwargs = _success_kwargs()
    kwargs["before_boot_ids"] = None
    kwargs["after_boot_ids"] = None
    kwargs["auth_before"] = None
    kwargs["auth_after"] = None

    checks = h28.evaluate_result(**kwargs)

    assert checks["reboot_count_source_available"] is False
    assert checks["exactly_one_reboot"] is False
    assert checks["succeeded"] is False


def test_injecting_session_forwards_reboot_and_raises_on_wait() -> None:
    """包装器必须转发真实 reboot，并在等待阶段抛出连接错误。"""
    inner = FakeSession()
    sleeps: list[float] = []
    proxy = h28.RebootWaitInterruptingSession(
        inner,
        drop_after_s=0.5,
        sleep=sleeps.append,
    )

    assert proxy.ip == "192.168.1.76"
    proxy.reboot()
    with pytest.raises(DeviceConnectionError) as caught:
        proxy.wait_until_ready(180.0)

    assert inner.reboot_calls == 1
    assert proxy.reboot_calls == 1
    assert proxy.wait_calls == [180.0]
    assert sleeps == [0.5]
    assert "lost network access" in str(caught.value)


def test_injecting_session_does_not_hide_reboot_errors() -> None:
    """真实 reboot 抛出的异常必须原样上抛，不能伪装成注入成功。"""

    class FailingSession(FakeSession):
        def reboot(self) -> None:
            self.reboot_calls += 1
            raise DeviceConnectionError("reboot command failed", stage="session")

    proxy = h28.RebootWaitInterruptingSession(FailingSession(), sleep=lambda _s: None)

    with pytest.raises(DeviceConnectionError):
        proxy.reboot()
    assert proxy.reboot_calls == 1


def test_probe_marks_failed_and_does_not_reboot_twice(config: Any) -> None:
    """完整假流程：等待注入失败、设备自行重启一次 → 通过。"""
    pre = FakeSession(boot_id="a" * 32, auth_count=3)
    after = FakeSession(
        boot_id="b" * 32,
        boot_ids=["a" * 32, "b" * 32],
        auth_count=4,
        states=(),
    )
    factory = FakeFactory([pre, after])

    report = h28.probe(
        "192.168.1.76",
        config,
        factory=factory,
        reboot_service=RebootService(),
        port_probe=lambda *_args, **_kwargs: False,
        injection_sleep=lambda _s: None,
    )

    assert report["checks"]["succeeded"] is True
    assert pre.reboot_calls == 1
    assert after.wait_calls, "恢复必须由新会话等待"
    assert report["outcome"]["ready"] is False
    assert "lost network access" in report["outcome"]["reason"]
    # 只允许只读取证命令；不得出现升级、上传或烧写命令。
    commands = " ".join(command for command, _sudo in pre.commands + after.commands)
    for forbidden in ("flash", "upload", "ymodem", "install", "enable"):
        assert forbidden not in commands.lower()


def test_probe_refuses_to_reboot_when_motors_enabled(config: Any) -> None:
    """任一一轴使能时必须拒绝重启，且不调用 reboot。"""
    session = FakeSession(states=(False, True))
    factory = FakeFactory([session])

    report = h28.probe(
        "192.168.1.76",
        config,
        factory=factory,
        port_probe=lambda *_args, **_kwargs: False,
        injection_sleep=lambda _s: None,
    )

    assert session.reboot_calls == 0
    assert report["checks"]["succeeded"] is False
    names = {step["name"] for step in report["steps"]}
    assert "motors-disabled" in names


def test_probe_fails_when_boot_id_unchanged(config: Any) -> None:
    """设备没有真正重启（boot_id 未变）时不能判通过。"""
    pre = FakeSession(boot_id="a" * 32, auth_count=3)
    after = FakeSession(boot_id="a" * 32, auth_count=3, states=())
    report = h28.probe(
        "192.168.1.76",
        config,
        factory=FakeFactory([pre, after]),
        reboot_service=RebootService(),
        port_probe=lambda *_args, **_kwargs: False,
        injection_sleep=lambda _s: None,
    )

    assert report["checks"]["boot_id_changed"] is False
    assert report["checks"]["succeeded"] is False


def test_read_motor_states_waits_for_rich_report() -> None:
    """SDK 刚连接时的 -1 应重试，不能立即判定为读取失败。"""

    class FlakySession(FakeSession):
        def __init__(self) -> None:
            super().__init__()
            self.state_calls = 0

        def read_motor_enable_states(self) -> tuple[bool, ...]:
            self.state_calls += 1
            if self.state_calls < 3:
                raise DeviceReadError(
                    "motor_enable_states[1] is -1; expected 0 or 1",
                    stage="sdk",
                )
            return (False, False, False)

    session = FlakySession()
    now = [0.0]

    def _sleep(seconds: float) -> None:
        now[0] += seconds

    states = h28._read_motor_states(
        session,
        timeout_s=10.0,
        sleep=_sleep,
        clock=lambda: now[0],
    )

    assert states == (False, False, False)
    assert session.state_calls == 3


def test_recover_retries_a_transient_connect_failure(config: Any) -> None:
    """恢复阶段端口刚开但 SSH 未稳定时，必须换新会话重试。"""

    class TransientSession(FakeSession):
        def wait_until_ready(self, timeout_s: float) -> bool:
            self.wait_calls.append(timeout_s)
            raise RemoteCommandError(
                "cannot start remote command: Timeout opening channel",
                stage="ssh",
            )

    transient = TransientSession(boot_id="b" * 32, boot_ids=["a" * 32, "b" * 32])
    steady = FakeSession(boot_id="b" * 32, boot_ids=["a" * 32, "b" * 32], auth_count=4)

    outcome = h28._recover(
        "192.168.1.76",
        config,
        FakeFactory([transient, steady]),
        timeout_s=120.0,
        sleep=lambda _s: None,
    )

    assert outcome["ready"] is True
    assert outcome["attempts"] == 2
    assert len(outcome["attempt_errors"]) == 1
    assert outcome["boot_id"] == "b" * 32


def test_list_boot_ids_falls_back_to_sudo() -> None:
    """普通权限读不到 journal 时必须尝试 sudo。"""

    class RestrictedSession(FakeSession):
        def execute_command(
            self,
            command: str,
            *,
            timeout_s: float,
            sudo: bool = False,
        ) -> RemoteCommandResult:
            self.commands.append((command, sudo))
            if "journalctl" in command and not sudo:
                return RemoteCommandResult(exit_status=1, stdout="", stderr="denied")
            return RemoteCommandResult(
                exit_status=0,
                stdout=f" 0 {'c' * 32} Wed 2026-12-07\n",
                stderr="",
            )

    session = RestrictedSession()

    assert h28._list_boot_ids(session, 10.0) == ["c" * 32]
    assert [sudo for command, sudo in session.commands if "journalctl" in command] == [
        False,
        True,
    ]


def test_probe_requires_explicit_flag(config: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """未显式授权时 main 必须拒绝执行。"""
    monkeypatch.setattr(h28, "_load_config", lambda: config)

    exit_code = h28.main(["--ip", "192.168.1.76"])

    assert exit_code == 2
