"""Serial and boot-protocol infrastructure.

Boot-frame construction, Ymodem-1K transfer, and serial-device switching are
not implemented: their verified source (``arm_tool.tar.gz`` / ``flash.py``) and
hardware confirmation are Phase 0 items. Only the verified CRC helper exists.
"""

from xarm_upgrader.infrastructure.serial.crc16 import crc_modbus

__all__ = ["crc_modbus"]
