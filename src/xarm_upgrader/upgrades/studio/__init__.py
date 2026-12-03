"""Studio 升级模块。"""

from __future__ import annotations

from xarm_upgrader.upgrades.studio.installer import StudioInstaller, StudioUpgrader
from xarm_upgrader.upgrades.studio.package import StudioPackageInfo, read_package_info
from xarm_upgrader.upgrades.studio.script import INSTALL_SCRIPT

__all__ = [
    "INSTALL_SCRIPT",
    "StudioInstaller",
    "StudioPackageInfo",
    "StudioUpgrader",
    "read_package_info",
]
