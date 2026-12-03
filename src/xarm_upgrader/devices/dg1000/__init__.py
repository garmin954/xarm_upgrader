"""DG1000 设备适配器。"""

from xarm_upgrader.devices.dg1000.architecture import (
    ensure_supported_architecture,
    parse_uname_machine,
    read_architecture,
)
from xarm_upgrader.devices.dg1000.identity import (
    read_dg1000_identity,
    validate_device_identity,
)
from xarm_upgrader.devices.dg1000.version_reader import Dg1000VersionReader

__all__ = [
    "Dg1000VersionReader",
    "ensure_supported_architecture",
    "parse_uname_machine",
    "read_architecture",
    "read_dg1000_identity",
    "validate_device_identity",
]
