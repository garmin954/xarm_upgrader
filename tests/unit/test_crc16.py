"""CRC16-Modbus 测试。

三组证据：

1. 标准 Modbus 校验值 ``123456789`` → ``0x4B37``（低字节在前 → ``37 4B``）；
2. 归档内真实复位帧常量（``joint_update2.py`` 的 10 条旧帧 + 10 条新帧）；
3. **旧工具真实函数的黄金向量**：2026-12-03 直接加载
   ``xarm_new_product_tool/handlers/fittings/common_modules/crc16.py`` 采集，
   含全部 1 字节、全部 2 字节输入的摘要，防止将来"优化"成别的多项式。

本测试不连接设备、不发送任何帧。
"""

from __future__ import annotations

import hashlib

import pytest

from xarm_upgrader.infrastructure.serial.crc16 import crc_modbus

# ---------------------------------------------------------------------------
# 1. 标准向量
# ---------------------------------------------------------------------------


def test_standard_modbus_check_value() -> None:
    """Modbus 规范的 ``123456789`` 校验值：CRC=0x4B37，低字节先发 → 37 4B。"""
    assert crc_modbus(b"123456789") == bytes.fromhex("374B")


def test_empty_input_returns_initial_value() -> None:
    """空输入返回初值 0xFFFF（旧实现同样返回 ``ff ff``）。"""
    assert crc_modbus(b"") == bytes.fromhex("FFFF")


# ---------------------------------------------------------------------------
# 2. 归档内真实帧常量（tools/arm_tool.tar.gz:joint_flash/joint_update2.py）
# ---------------------------------------------------------------------------

#: 旧版软复位帧：``AA <id> 64 06 07 00 01 <CRC lo> <CRC hi>``。
_OLD_RESET_FRAMES = {
    1: "AA 01 64 06 07 00 01 11 9A",
    2: "AA 02 64 06 07 00 01 11 A9",
    3: "AA 03 64 06 07 00 01 10 78",
    4: "AA 04 64 06 07 00 01 11 CF",
    5: "AA 05 64 06 07 00 01 10 1E",
    6: "AA 06 64 06 07 00 01 10 2D",
    7: "AA 07 64 06 07 00 01 11 FC",
    8: "AA 08 64 06 07 00 01 11 03",
    9: "AA 09 64 06 07 00 01 10 D2",
    10: "AA 0A 64 06 07 00 01 10 E1",
}

#: 新版软复位帧：``AA 0D 00 02 <id> <id> 02 07 06 01 00 <CRC lo> <CRC hi>``。
_NEW_RESET_FRAMES = {
    1: "AA 0D 00 02 01 01 02 07 06 01 00 BD 29",
    2: "AA 0D 00 02 02 02 02 07 06 01 00 8E 1A",
    3: "AA 0D 00 02 03 03 02 07 06 01 00 9F 0B",
    4: "AA 0D 00 02 04 04 02 07 06 01 00 E8 7C",
    5: "AA 0D 00 02 05 05 02 07 06 01 00 F9 6D",
    6: "AA 0D 00 02 06 06 02 07 06 01 00 CA 5E",
    7: "AA 0D 00 02 07 07 02 07 06 01 00 DB 4F",
    8: "AA 0D 00 02 08 08 02 07 06 01 00 24 B0",
    9: "AA 0D 00 02 09 09 02 07 06 01 00 35 A1",
    10: "AA 0D 00 02 0A 0A 02 07 06 01 00 06 92",
}


def test_verified_soft_reset_frame_vectors() -> None:
    """三个手工反算过的帧：id=1 → 11 9A，id=3 → 10 78，id=9 → 10 D2。"""
    for board_id, expected in ((1, "119a"), (3, "1078"), (9, "10d2")):
        frame = bytes((0xAA, board_id, 0x64, 0x06, 0x07, 0x00, 0x01))
        assert crc_modbus(frame).hex() == expected


@pytest.mark.parametrize("board_id", sorted(_OLD_RESET_FRAMES))
def test_old_reset_frames_match_archive_constants(board_id: int) -> None:
    """归档里写死的 10 条旧帧，其 CRC 必须能被本实现复现。"""
    frame = bytes.fromhex(_OLD_RESET_FRAMES[board_id])
    assert frame[0] == 0xAA
    assert frame[1] == board_id
    assert frame[-2:] == crc_modbus(frame[:-2])


@pytest.mark.parametrize("board_id", sorted(_NEW_RESET_FRAMES))
def test_new_reset_frames_match_archive_constants(board_id: int) -> None:
    """归档里写死的 10 条新帧，其 CRC 必须能被本实现复现。"""
    frame = bytes.fromhex(_NEW_RESET_FRAMES[board_id])
    assert frame[:4] == bytes.fromhex("AA 0D 00 02")
    assert frame[4] == board_id
    assert frame[5] == board_id
    assert frame[-2:] == crc_modbus(frame[:-2])


# ---------------------------------------------------------------------------
# 3. 旧工具真实函数的黄金向量（2026-12-03 从旧项目加载函数后采集）
# ---------------------------------------------------------------------------

#: ``(输入 hex, 旧实现输出 hex)``；输入为空串表示 ``b""``。
OLD_TOOL_GOLDEN_VECTORS: tuple[tuple[str, str], ...] = (
    ("", "ffff"),
    ("00", "bf40"),
    ("ff", "ff00"),
    ("55464143544f5259", "34af"),  # b"UFACTORY"
    ("313233343536373839", "374b"),  # b"123456789"
    ("aa016406070001", "119a"),
    ("aa0d000209090207060100", "35a1"),
    ("a5", "7f3b"),
    ("4dca", "b4b7"),
    ("182530bb1d", "bdf8"),
    ("6d132cded6237b", "b660"),
    ("2ed91e3f721fcb1971174494d6", "779f"),
)

#: 全部 65,536 个双字节输入按行序拼接后 CRC 输出的 SHA256。
#: 该值由旧工具真实函数生成；任何多项式/初值/字节序改动都会让它变化。
OLD_TOOL_TWO_BYTE_DIGEST = "baf9f39ac92af1ee0ea19bef32dedb4ca9b147214d7011574eb4614f6bc14d9f"


@pytest.mark.parametrize(("data_hex", "expected"), OLD_TOOL_GOLDEN_VECTORS)
def test_matches_old_tool_golden_vectors(data_hex: str, expected: str) -> None:
    assert crc_modbus(bytes.fromhex(data_hex)).hex() == expected


def test_matches_old_tool_for_every_two_byte_input() -> None:
    """穷举全部 2 字节输入，与旧工具函数的摘要比对。

    比抽样更可靠：如果多项式或初值被改，几乎必然在这里失败。
    """
    digest = hashlib.sha256()
    for high in range(256):
        for low in range(256):
            digest.update(crc_modbus(bytes((high, low))))
    assert digest.hexdigest() == OLD_TOOL_TWO_BYTE_DIGEST


def test_long_input_is_stable() -> None:
    """1024 字节（Ymodem-1K 数据块大小）输入结果与旧工具一致。"""
    data = bytes((index * 37 + 11) & 0xFF for index in range(1024))
    assert crc_modbus(data).hex() == "7ad5"


# ---------------------------------------------------------------------------
# 4. 接口约定
# ---------------------------------------------------------------------------


def test_returns_two_bytes_low_first() -> None:
    result = crc_modbus(b"123456789")
    assert isinstance(result, bytes)
    assert len(result) == 2
    assert result == bytes.fromhex("374B")
    # 低字节在前：15 位以上非零时才需要交换，这里验证高低字节位置
    assert result[0] == 0x37
    assert result[1] == 0x4B


def test_accepts_bytearray_and_memoryview() -> None:
    expected = crc_modbus(b"123456789")
    assert crc_modbus(bytearray(b"123456789")) == expected
    assert crc_modbus(memoryview(b"123456789")) == expected


def test_rejects_text_input() -> None:
    """不做隐式编码：``str`` 输入属于上层协议错误。"""
    with pytest.raises(TypeError):
        crc_modbus("123456789")  # type: ignore[arg-type]
