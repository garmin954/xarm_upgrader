"""每台设备一个会话的创建入口。

``XArmControllerFactory`` 实现 ``DeviceFactory`` 协议，API 只依赖协议。
``open()`` 只构造未连接的会话，``connect()`` 由编排层调用；每次调用都
新建会话，绝不复用 SDK 实例或 SSH 连接：重跑必须重新连接、重新识别。
"""

from __future__ import annotations

import os
import socket
import uuid
from collections.abc import Callable

from xarm_upgrader.config.constants import COMMAND_TIMEOUT_S
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.xarm_controller.session import (
    SessionOptions,
    XArmControllerSession,
    default_sdk_factory,
)
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter


def default_client_id() -> str:
    """本机客户端标识：主机名 + 用户名，仅用于区分锁的写入者，不做认证。

    取不到时退回 GUID，目标是唯一而非可读。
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

    ``client_id`` 是本机标识，写进设备锁，用于跨机器区分同名 PID；
    ``task_id`` 每次 ``open()`` 重新生成，便于追溯运行；``lock_pid`` 是本机
    当前进程号，设备上没有本工具的进程。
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
            command_timeout_s=COMMAND_TIMEOUT_S,
            transfer_timeout_s=COMMAND_TIMEOUT_S,
            client_id=self._client_id or default_client_id(),
            task_id=self._task_id_factory(),
            lock_pid=os.getpid(),
        )
        return XArmControllerSession(
            ip=ip,
            options=options,
            transport_factory=self._transport_factory,  # type: ignore[arg-type]
            sdk_factory=self._sdk_factory,  # type: ignore[arg-type]
            # 只读取本次启用模块的版本：关节/末端版本仅对应模块升级时需要，
            # 未启用时不应让它们的 code 10 阻断 Safe/PWR 等无关模块。
            version_items=config.common.enabled_items,
            reporter=self._reporter,
        )


def _default_transport_factory() -> object:
    """延迟导入 Paramiko 传输，保持基础安装不依赖 paramiko。

    现场控制器没有预置在用户 ``known_hosts`` 中；与旧生产工具一致，正式
    设备连接自动接受未知主机密钥，避免每次换设备或换客户端都要手工维护
    ``known_hosts``。已知主机若密钥冲突仍会被 Paramiko 拒绝；本设置不会
    删除或改写用户 ``known_hosts``。
    """
    from xarm_upgrader.infrastructure.ssh.paramiko_transport import ParamikoSshTransport

    return ParamikoSshTransport(allow_unknown_host_key=True)


__all__ = [
    "XArmControllerFactory",
    "default_client_id",
]
