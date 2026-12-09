"""Public package exports."""

import sys

# 本项目是本地工具：导入包后禁止继续写字节码，避免源码树出现大量 __pycache__。
sys.dont_write_bytecode = True

from xarm_upgrader._version import __version__  # noqa: E402
from xarm_upgrader.api import run_upgrade  # noqa: E402

__all__ = ["__version__", "run_upgrade"]
