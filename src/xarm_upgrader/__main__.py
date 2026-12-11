"""Allow ``python -m xarm_upgrader``."""

import sys

if __name__ == "__main__":
    # 与 upgrade.py 一致：从源码树运行时尽量不在仓库里生成 __pycache__。
    # 只在工具自己的进程里设置，不放进包初始化，避免影响导入本包的下游项目。
    sys.dont_write_bytecode = True
    from xarm_upgrader.cli import main

    raise SystemExit(main())
