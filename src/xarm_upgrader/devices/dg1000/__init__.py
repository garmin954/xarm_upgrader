"""DG1000 device adapter."""

from xarm_upgrader.devices.dg1000.identity import validate_dg1000_identity
from xarm_upgrader.devices.dg1000.version_reader import Dg1000VersionReader

__all__ = ["Dg1000VersionReader", "validate_dg1000_identity"]
