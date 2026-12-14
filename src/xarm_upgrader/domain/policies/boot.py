"""末端板 Boot ID 判定策略。

1.x 末端板 → Boot ID 1（旧 tgpio）
2.x / 3.x 末端板 → Boot ID 9（新版 1300 / Lite6 / 850）

按**解析后的 major** 判断；版本不可解析或 major 未知时直接阻断，
不落到任何默认值。
"""

from __future__ import annotations

from xarm_upgrader.domain.exceptions import VersionPolicyError
from xarm_upgrader.domain.models.version import Version

#: 旧版末端板的 Boot 引导 ID。
END_IO_BOOT_ID_LEGACY = 1
#: 新版末端板的 Boot 引导 ID。
END_IO_BOOT_ID_NEW = 9
#: 依次映射到 Boot ID 的末端板版本 major。
END_IO_BOOT_ID_BY_MAJOR: dict[int, int] = {
    1: END_IO_BOOT_ID_LEGACY,
    2: END_IO_BOOT_ID_NEW,
    3: END_IO_BOOT_ID_NEW,
}


def end_io_boot_id(version: Version) -> int:
    """按末端板版本决定 Boot ID。

    版本不可解析（含 ``'*.*.*'``）或 major 不在 1/2/3 时抛
    ``VersionPolicyError``，不得用任何默认值代替。
    """
    if not version.is_parseable:
        raise VersionPolicyError(
            f"end io version {version.raw!r} is not parseable; refusing to guess a boot id",
            stage="boot",
        )
    major = version.major
    if major is None or major not in END_IO_BOOT_ID_BY_MAJOR:
        raise VersionPolicyError(
            f"end io version {version.raw!r} has an unsupported major; refusing to guess a boot id",
            stage="boot",
        )
    return END_IO_BOOT_ID_BY_MAJOR[major]


__all__ = [
    "END_IO_BOOT_ID_BY_MAJOR",
    "END_IO_BOOT_ID_LEGACY",
    "END_IO_BOOT_ID_NEW",
    "end_io_boot_id",
]
