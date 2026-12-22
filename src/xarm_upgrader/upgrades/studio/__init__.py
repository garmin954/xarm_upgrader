"""Studio 升级模块。

对外暴露编排层与诊断脚本需要的入口：``StudioUpgrader``（安装事务）、
``StudioService``（服务进程停止/启动/重启）、``read_package_info``（预检阶段读取
包结构）以及服务控制结果与远端启动脚本常量。远端布局、安装脚本与安装器
实现都属于 module 内部细节。
"""

from __future__ import annotations

from xarm_upgrader.upgrades.studio.installer import (
    STUDIO_INSTALL_TIMEOUT_S,
    StudioUpgrader,
)
from xarm_upgrader.upgrades.studio.layout import REMOTE_START_LOG, REMOTE_START_SCRIPT
from xarm_upgrader.upgrades.studio.package import StudioPackageInfo, read_package_info
from xarm_upgrader.upgrades.studio.service import (
    STUDIO_RESTART_POLL_S,
    STUDIO_RESTART_TIMEOUT_S,
    StudioRestartResult,
    StudioService,
    StudioStartResult,
    StudioStopResult,
)

__all__ = [
    "REMOTE_START_LOG",
    "REMOTE_START_SCRIPT",
    "STUDIO_INSTALL_TIMEOUT_S",
    "STUDIO_RESTART_POLL_S",
    "STUDIO_RESTART_TIMEOUT_S",
    "StudioPackageInfo",
    "StudioRestartResult",
    "StudioService",
    "StudioStartResult",
    "StudioStopResult",
    "StudioUpgrader",
    "read_package_info",
]
