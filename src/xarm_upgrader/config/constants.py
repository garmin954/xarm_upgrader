"""不通过 INI 配置暴露的固定运行参数。

这两个值此前位于 ``[common]`` 配置段；现改为代码常量，配置文件不再接受
对应键。修改必须通过代码评审，不能由现场配置覆盖。
"""

from __future__ import annotations

#: 单条远端命令与文件传输的固定超时（秒）。
COMMAND_TIMEOUT_S = 60.0

#: 驱动烧写自动重试次数；没有硬件团队书面确认前固定为 0。
FLASH_RETRY = 0

__all__ = ["COMMAND_TIMEOUT_S", "FLASH_RETRY"]
