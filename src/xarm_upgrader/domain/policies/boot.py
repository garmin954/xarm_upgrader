"""末端板 Boot ID 判定策略。

规则来自控制器端 `flash.py` 的实际代码（`joint_flash/joint_update2.py:167`
经归档 `tools/arm_tool.tar.gz` 核实）与生产配置 `config.py:77-80`：

    1.x 末端板 → Boot ID 1（旧 tgpio）
    2.x / 3.x 末端板 → Boot ID 9（新版，1300 / Lite6 / 850）

旧代码用 ``io_version[0] == '1'`` 做首字符判断，有两个边界错误：

* ``'*.*.*'``（读取失败时的 SDK 返回值）首字符不是 ``'1'``，会被误判为新版；
* ``'10.x'`` 首字符是 ``'1'``，会被误判为旧版。

因此这里按**解析后的 major** 判断，未知 major 直接阻断，不落到任何默认值。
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
