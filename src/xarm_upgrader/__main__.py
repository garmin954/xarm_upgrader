"""Allow ``python -m xarm_upgrader``."""

from xarm_upgrader.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
