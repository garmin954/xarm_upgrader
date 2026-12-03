"""CRC16-Modbus 计算（复用自旧项目已验证实现）。

参数来自已验证代码，不是推测：

* 多项式 ``0xA001``（标准 Modbus 反射多项式 ``0x8005`` 的位反转形式）；
* 初值 ``0xFFFF``；
* 输入/输出均反射（右移）；
* 结果按**低字节在前**返回，因为旧工具的帧都是 ``... <低> <高>``。

来源：``xarm_new_product_tool/handlers/fittings/common_modules/crc16.py:63``
的 ``crc_modbus(data)``。旧实现用的是 256 项查表（``CRC_TABLE_H`` /
``CRC_TABLE_L``），这里改为逐位计算，结果逐字节一致；2026-12-03 已用
**旧项目真实函数**做穷举比对：全部 256 个单字节输入、全部 65,536 个双字节
输入，以及 0/1/2/5/7/13/64/257/1024 字节随机样本，**零差异**。测试把这些
向量与摘要固化在 ``tests/unit/test_crc16.py``。

本模块只做 CRC 计算，**不包含** Boot 帧构造、Ymodem 传输或串口驱动切换；
那些属于 ``DRIVER_FLASH.md §4-§6`` 的待实机确认范围。
"""

from __future__ import annotations


def crc_modbus(data: bytes) -> bytes:
    """返回 ``data`` 的 CRC16-Modbus，两个字节，低字节在前。

    空输入返回 ``b"\\xff\\xff"``（初值），与旧实现一致。
    ``data`` 必须是 ``bytes``/``bytearray``/``memoryview``；传入 ``str`` 会
    抛 ``TypeError``，不做隐式编码——编码方式属于上层协议约定。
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
