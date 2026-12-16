"""``XArmControllerFactory`` 的单元测试。

工厂不连接设备：``open()`` 只构造对象。因此这里能检查的全部是"配置是否
正确传递"，而不是网络行为。
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from typing import Any

import pytest

from xarm_upgrader.config.constants import COMMAND_TIMEOUT_S
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import (
    XArmControllerFactory,
    default_client_id,
)
from xarm_upgrader.devices.xarm_controller.session import XArmControllerSession
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import ConfigurationError

IP = "192.168.1.76"


def _factory(**overrides: Any) -> XArmControllerFactory:
    values: dict[str, Any] = {
        "transport_factory": lambda: object(),
        "sdk_factory": lambda ip: object(),
        "client_id": "host-a@tester",
        "task_id_factory": lambda: "task-fixed",
    }
    values.update(overrides)
    return XArmControllerFactory(**values)  # type: ignore[arg-type]


def test_factory_returns_a_disconnected_session(app_config: AppConfig) -> None:
    session = _factory().open(IP, config=app_config)
    assert isinstance(session, XArmControllerSession)
    assert session.ip == IP
    # 构造不等于连接：任何写操作或读取都应报"未连接"
    from xarm_upgrader.domain.exceptions import ConnectionError as DeviceConnectionError

    with pytest.raises(DeviceConnectionError):
        session.read_versions()


def test_factory_propagates_ssh_and_timeout_settings(app_config: AppConfig) -> None:
    session = _factory().open(IP, config=app_config)
    options = session._options  # 白盒检查：工厂不暴露选项，测试直接读

    assert options.ssh_port == app_config.ssh.port
    assert options.username == app_config.ssh.username
    assert options.command_timeout_s == COMMAND_TIMEOUT_S
    assert options.transfer_timeout_s == COMMAND_TIMEOUT_S


def test_factory_scopes_version_reads_to_the_enabled_items(app_config: AppConfig) -> None:
    """会话只读取已启用模块的版本，避免无关模块阻断本次升级。"""
    narrow = dataclasses.replace(
        app_config,
        common=dataclasses.replace(
            app_config.common,
            enabled_items=(UpgradeItemType.SAFE,),
        ),
    )

    session = _factory().open(IP, config=narrow)

    assert session._version_items == frozenset({UpgradeItemType.SAFE})


def test_factory_records_the_local_pid_not_a_device_pid(app_config: AppConfig) -> None:
    """锁里的 PID 是本机进程号：设备上没有运行本工具的进程。"""
    session = _factory().open(IP, config=app_config)
    assert session._options.lock_pid == os.getpid()


def test_factory_gives_each_session_its_own_task_id(app_config: AppConfig) -> None:
    counter = {"n": 0}

    def _task_id() -> str:
        counter["n"] += 1
        return f"task-{counter['n']}"

    factory = _factory(task_id_factory=_task_id)
    first = factory.open(IP, config=app_config)
    second = factory.open(IP, config=app_config)

    assert first is not second, "每台设备必须是独立会话"
    assert first._options.task_id != second._options.task_id


def test_factory_client_id_defaults_to_this_machine() -> None:
    client_id = default_client_id()
    assert client_id.strip()
    assert "@" in client_id or client_id.startswith("client-")


def test_default_transport_accepts_unknown_host_keys_for_field_controllers() -> None:
    """正式设备连接不要求用户预先维护 known_hosts。"""
    from xarm_upgrader.devices.device_factory import _default_transport_factory

    transport = _default_transport_factory()
    assert transport._allow_unknown_host_key is True  # type: ignore[attr-defined]


def test_factory_never_carries_a_password(app_config: AppConfig) -> None:
    """工厂只传端口与用户名；密码在 connect() 时由凭据模块选择。"""
    session = _factory().open(IP, config=app_config)
    assert not hasattr(session._options, "password")
    assert "password" not in repr(session).lower()


def test_session_repr_never_contains_the_password(app_config: AppConfig) -> None:
    session = _factory().open(IP, config=app_config)
    assert "password" not in repr(session).lower()


def test_factory_requires_a_non_empty_ip(app_config: AppConfig) -> None:
    with pytest.raises(ConfigurationError):
        _factory().open("", config=app_config)


def test_factory_uses_the_config_paths_not_the_defaults(tmp_path: Path) -> None:
    """配置来自传入的 AppConfig，不是模块级常量。"""
    config_path = tmp_path / "custom.ini"
    config_path.write_text(
        """
[common]
ip_file = ips.txt
items = firmware
reboot_wait_s = 90
connect_timeout_s = 7
retry = 0
log_dir = log

[Paths]
package_root = packages
flash_tool_dir = tools

[ssh]
port = 2222
username = operator

[Versions]
firmware_xarm = 2.8.2
""".strip(),
        encoding="utf-8",
    )
    config = load_config(config_path)
    session = _factory().open(IP, config=config)

    assert session._options.ssh_port == 2222
    assert session._options.username == "operator"
    assert session._options.command_timeout_s == COMMAND_TIMEOUT_S
