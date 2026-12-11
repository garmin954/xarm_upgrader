"""板号身份的唯一事实来源。

板号、所属模块、远端 BIN 文件名和“是否需要当前 End IO 版本”这四个事实
只在 ``BOARD_SPECS`` 维护。``flash_tool`` 的烧写/上传路径与四个驱动升级器
都读这张表，新增板卡或调整 BIN 名称时只需要改这里。

板号 8（FT）与 12（基板）不在现行生产范围，因此不在表中；烧写工具会把
它们作为不支持板号拒绝，而不是猜测一个 BIN 名称。
"""

from __future__ import annotations

from dataclasses import dataclass

from xarm_upgrader.domain.enums.modules import UpgradeItemType

#: 末端板板号；只有它需要把当前 End IO 版本传给 ``flash.py`` 判定 Boot ID。
END_IO_BOARD_ID = 9
#: 安全板板号。
SAFE_BOARD_ID = 10
#: 电源板板号。
PWR_BOARD_ID = 11
#: 关节驱动板号范围；实际烧写个数由设备实时轴数决定。
SERVO_BOARD_IDS = tuple(range(1, 8))
#: 关节驱动板的远端 BIN 文件名（1..7 共用）。
SERVO_BIN_NAME = "uf_servo_app.bin"


@dataclass(frozen=True, slots=True)
class BoardSpec:
    """一块板卡的静态身份。"""

    board_id: int
    item: UpgradeItemType
    remote_bin: str
    needs_io_version: bool = False


#: 板号 -> 板卡身份。顺序不影响烧写顺序，顺序由升级器的板号元组决定。
BOARD_SPECS: dict[int, BoardSpec] = {
    **{board: BoardSpec(board, UpgradeItemType.SERVO, SERVO_BIN_NAME) for board in SERVO_BOARD_IDS},
    END_IO_BOARD_ID: BoardSpec(
        END_IO_BOARD_ID,
        UpgradeItemType.END_IO,
        "io_board_app.bin",
        needs_io_version=True,
    ),
    SAFE_BOARD_ID: BoardSpec(SAFE_BOARD_ID, UpgradeItemType.SAFE, "safe_board_app.bin"),
    PWR_BOARD_ID: BoardSpec(PWR_BOARD_ID, UpgradeItemType.PWR, "pwr_control_app.bin"),
}


def servo_board_ids(axis_count: int) -> tuple[int, ...]:
    """按设备实时轴数展开关节板号；不猜测、不截断。

    这里只拒绝非正数；板号是否存在由 ``flash_tool`` 对 ``BOARD_SPECS`` 的
    校验负责。这样超范围轴数仍会得到一份 ``check_boards`` 失败报告，而不是
    在构造请求时抛异常。
    """
    if axis_count <= 0:
        raise ValueError(f"axis_count must be positive, got {axis_count}")
    return tuple(range(1, axis_count + 1))


__all__ = [
    "BOARD_SPECS",
    "END_IO_BOARD_ID",
    "PWR_BOARD_ID",
    "SAFE_BOARD_ID",
    "SERVO_BIN_NAME",
    "SERVO_BOARD_IDS",
    "BoardSpec",
    "servo_board_ids",
]
