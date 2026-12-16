"""不通过 INI 配置暴露的固定运行参数。

命令超时此前位于 ``[common]`` 配置段；现改为代码常量，配置文件不再接受
``command_timeout_s`` 键。驱动烧写重试次数由 ``common.retry`` 控制。
"""

from __future__ import annotations

#: 单条远端命令与文件传输的固定超时（秒）。
COMMAND_TIMEOUT_S = 60.0

__all__ = ["COMMAND_TIMEOUT_S"]
