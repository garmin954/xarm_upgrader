"""CRC16-Modbus 计算。

参数固定为：多项式 ``0xA001``（标准 Modbus 反射多项式 ``0x8005`` 的位反转
形式）、初值 ``0xFFFF``、输入输出均反射（右移），结果按低字节在前返回。

本模块只做 CRC 计算，不含 Boot 帧构造、Ymodem 传输或串口驱动切换。
"""

from __future__ import annotations


def crc_modbus(data: bytes) -> bytes:
    """返回 ``data`` 的 CRC16-Modbus，两个字节，低字节在前。

    空输入返回初值 ``b"\\xff\\xff"``。``data`` 必须是 ``bytes``/
    ``bytearray``/``memoryview``；传入 ``str`` 会抛 ``TypeError``，不做隐式
    编码——编码方式属于上层协议约定。
    """
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return bytes((crc & 0xFF, (crc >> 8) & 0xFF))


__all__ = ["crc_modbus"]
