"""串口与 Boot 协议基础设施。

当前只提供 CRC 计算；Boot 帧构造、Ymodem-1K 传输和串口设备切换尚未实现。
"""

from xarm_upgrader.infrastructure.serial.crc16 import crc_modbus

__all__ = ["crc_modbus"]
