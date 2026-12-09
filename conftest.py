"""仓库级 pytest 引导：禁止写入字节码缓存，保持源码树整洁。"""

from __future__ import annotations

import sys

# pytest 在收集测试前加载根 conftest；此后导入的项目模块不再生成 __pycache__。
sys.dont_write_bytecode = True
