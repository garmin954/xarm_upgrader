"""Application 层自有、依赖配置的端口。

设备端口在 ``domain/ports.py``；``DeviceFactory`` 需要 ``AppConfig``，因此
放在 Application 层，避免 Domain 反向依赖配置。该端口只属于内部组合 seam，
由 ``operations.py`` 在组合点注入；不进入 ``XarmUpgrader`` 公开构造接口。
"""

from __future__ import annotations

from typing import Protocol

from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.ports import DeviceSession


class DeviceFactory(Protocol):
    """为一个 IP 创建未连接的会话。"""

    def open(self, ip: str, *, config: AppConfig) -> DeviceSession: ...


__all__ = ["DeviceFactory"]
