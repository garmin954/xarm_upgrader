"""每台设备一个会话的创建入口。

``PendingDeviceFactory`` 保留为"明确未实现"的占位（Phase 1 骨架的默认值），
``XArmControllerFactory`` 是真实实现。两者都满足
``application.ports.DeviceFactory`` 协议，API 只需要换一个对象，不必改调用方。

工厂**不打开连接**：``open()`` 只构造会话对象，``connect()`` 由编排层调用。
这样「构造会话」与「占用 SSH/SDK 连接」的时机分开，测试可以只检查工厂
是否给出正确配置，而不触网。

每台设备独立：工厂每次都新建会话，绝不复用 SDK 实例或 SSH 连接
（AGENTS.md 规则 11：重跑必须重新连接）。
"""

from __future__ import annotations

import os
import socket
import uuid
from collections.abc import Callable

from xarm_upgrader.application.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.xarm_controller.session import (
    SessionOptions,
    XArmControllerSession,
    default_sdk_factory,
)
from xarm_upgrader.domain.exceptions import UpgradeNotImplementedError
from xarm_upgrader.domain.ports import DeviceSession


class PendingDeviceFactory:
    """Phase 1 placeholder; no socket, SSH, or SDK connection is opened."""

    def open(self, ip: str, *, config: AppConfig) -> DeviceSession:
        raise UpgradeNotImplementedError(
            "device session creation is not implemented in the Phase 1 skeleton",
            stage="device",
        )


def default_client_id() -> str:
    """本机客户端标识：主机名 + 用户名。

    只用于区分"同一把锁是谁写的"，不用于认证。取不到时退回 GUID——
    目标是唯一，而不是可读。
    """
    try:
        host = socket.gethostname().strip()
    except OSError:
        host = ""
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    parts = [part for part in (host, user) if part]
    return "@".join(parts) if parts else f"client-{uuid.uuid4().hex[:8]}"


class XArmControllerFactory:
    """构造真实的 xArm 控制器会话（当前为 Lite6/DG1000），但不连接。

    ``client_id`` / ``task_id`` / ``lock_pid`` 由工厂统一生成：

    * ``client_id``：本机标识，写进设备锁，用于跨机器区分同名 PID；
    * ``task_id``：每次 ``open()`` 一个新 ID，便于从锁记录追溯是哪一次运行；
    * ``lock_pid``：**本机**当前进程号（不是设备上的进程，设备上没有本工具的进程）。
    """

    def __init__(
        self,
        *,
        transport_factory: Callable[[], object] | None = None,
        sdk_factory: Callable[[str], object] = default_sdk_factory,
        client_id: str | None = None,
        task_id_factory: Callable[[], str] | None = None,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._transport_factory = transport_factory or _default_transport_factory
        self._sdk_factory = sdk_factory
        self._client_id = client_id
        self._task_id_factory = task_id_factory or (lambda: uuid.uuid4().hex)
        self._reporter = reporter

    def open(self, ip: str, *, config: AppConfig) -> DeviceSession:
        """构造一个未连接的会话；每次调用都是全新实例。"""
        options = SessionOptions(
            ssh_port=config.ssh.port,
            username=config.ssh.username,
            command_timeout_s=config.common.command_timeout_s,
            transfer_timeout_s=config.common.command_timeout_s,
            client_id=self._client_id or default_client_id(),
            task_id=self._task_id_factory(),
            lock_pid=os.getpid(),
        )
        return XArmControllerSession(
            ip=ip,
            options=options,
            transport_factory=self._transport_factory,  # type: ignore[arg-type]
            sdk_factory=self._sdk_factory,  # type: ignore[arg-type]
            # 只读取本次启用模块的版本：关节/末端版本仅在对应模块升级时
            # 需要，未启用时不应让 get_servo_version/get_tgpio_version 的
            # code 10 阻断 Safe/PWR 等无关模块。
            version_items=config.common.enabled_items,
            reporter=self._reporter,
        )


def _default_transport_factory() -> object:
    """延迟导入 Paramiko 传输，保持基础安装不依赖 paramiko。"""
    from xarm_upgrader.infrastructure.ssh.paramiko_transport import ParamikoSshTransport

    return ParamikoSshTransport()


__all__ = [
    "PendingDeviceFactory",
    "XArmControllerFactory",
    "default_client_id",
]
