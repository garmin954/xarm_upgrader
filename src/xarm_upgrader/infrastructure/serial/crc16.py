"""CRC16-Modbus helper reused from the verified old tool.

Parameters verified in docs/DRIVER_FLASH.md §0: polynomial 0xA001, initial
value 0xFFFF, reflected, low byte transmitted first. This module intentionally
does not contain Boot frame or Ymodem behavior.
"""

from __future__ import annotations


def crc_modbus(data: bytes) -> bytes:
    """Return the CRC16-Modbus of ``data`` as two bytes, low byte first."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return bytes((crc & 0xFF, (crc >> 8) & 0xFF))
