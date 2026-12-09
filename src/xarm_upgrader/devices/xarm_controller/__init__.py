"""xArm 控制器设备适配器（当前覆盖 Lite6/DG1000）。"""

from xarm_upgrader.devices.xarm_controller.architecture import (
    ensure_supported_architecture,
    parse_uname_machine,
    read_architecture,
)
from xarm_upgrader.devices.xarm_controller.identity import (
    read_lite6_identity,
    validate_device_identity,
)
from xarm_upgrader.devices.xarm_controller.version_reader import XArmControllerVersionReader

__all__ = [
    "XArmControllerVersionReader",
    "ensure_supported_architecture",
    "parse_uname_machine",
    "read_architecture",
    "read_lite6_identity",
    "validate_device_identity",
]
