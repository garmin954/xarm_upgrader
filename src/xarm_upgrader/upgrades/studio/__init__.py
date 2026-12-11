"""Studio 升级模块。

对外只暴露编排层需要的两个入口：``StudioUpgrader``（安装事务）与
``read_package_info``（预检阶段读取包结构）。远端布局、安装脚本与安装器
实现都属于 module 内部细节。
"""

from __future__ import annotations

from xarm_upgrader.upgrades.studio.installer import StudioUpgrader
from xarm_upgrader.upgrades.studio.package import StudioPackageInfo, read_package_info

__all__ = [
    "StudioPackageInfo",
    "StudioUpgrader",
    "read_package_info",
]
