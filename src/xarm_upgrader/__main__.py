"""支持 ``python -m xarm_upgrader``。"""

import sys

if __name__ == "__main__":
    # 仅在本进程关闭字节码写入，避免仓库生成 __pycache__；不放进包初始化。
    sys.dont_write_bytecode = True
    from xarm_upgrader.cli import main

    raise SystemExit(main())
