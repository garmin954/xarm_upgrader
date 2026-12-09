"""Command-line entry point for xarm-batch-upgrader."""

import sys

if __name__ == "__main__":
    # 禁止在源码树中生成 __pycache__；必须在导入项目包之前设置。
    sys.dont_write_bytecode = True
    from xarm_upgrader.cli import main

    raise SystemExit(main())
