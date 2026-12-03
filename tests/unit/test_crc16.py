"""CRC16-Modbus test vectors."""

from __future__ import annotations

from xarm_upgrader.infrastructure.serial.crc16 import crc_modbus


def test_standard_modbus_check_value() -> None:
    assert crc_modbus(b"123456789") == bytes.fromhex("374B")


def test_verified_soft_reset_frame_vectors() -> None:
    for board_id, expected in ((1, "119a"), (3, "1078"), (9, "10d2")):
        frame = bytes((0xAA, board_id, 0x64, 0x06, 0x07, 0x00, 0x01))
        assert crc_modbus(frame).hex() == expected


# Constants copied from tools/arm_tool.tar.gz:joint_flash/joint_update2.py.
# These are protocol samples, not a hardware-verified implementation.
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


def test_all_old_soft_reset_frames_have_modbus_crc() -> None:
    for board_id, raw in _OLD_RESET_FRAMES.items():
        frame = bytes.fromhex(raw)
        assert frame[0] == 0xAA
        assert frame[1] == board_id
        assert frame[-2:] == crc_modbus(frame[:-2])


def test_all_new_soft_reset_frames_have_modbus_crc() -> None:
    for board_id, raw in _NEW_RESET_FRAMES.items():
        frame = bytes.fromhex(raw)
        assert frame[:4] == bytes.fromhex("AA 0D 00 02")
        assert frame[4] == board_id
        assert frame[5] == board_id
        assert frame[-2:] == crc_modbus(frame[:-2])
