"""Studio 安装的远端布局与关键文件清单。

这是 Studio artifact 的**唯一事实来源**：远端安装目录、上传包 / 安装脚本 /
日志 / release_config 的位置，以及必须存在且大小匹配的关键文件。安装器与
包解析器都从这里取，避免两边各维护一份路径。

``script.py`` 是从生产工具逐字移植的 shell 脚本，脚本内的路径写死、不能
参数化；``tests/unit/test_studio_layout.py`` 固定脚本与清单的一致性，防止
某一侧单独改动后漂移。

本模块只描述 "Studio 包与安装落在哪里、必须有哪些文件"，不执行任何 I/O。
"""

from __future__ import annotations

INNER_PREFIX = "xarm/software/"

REMOTE_ROOT = "/home/uf/.UFACTORY/xarm"
REMOTE_SOFTWARE_DIR = f"{REMOTE_ROOT}/software"
REMOTE_BACKUP_DIR = f"{REMOTE_ROOT}/software-bak"
REMOTE_UPLOAD_DIR = "/home/uf/.UFACTORY"
REMOTE_SCRIPT_PATH = "/home/uf/install_studio.sh"
REMOTE_LOG_PATH = "/home/uf/install_studio.log"
REMOTE_RELEASE_CONFIG = f"{REMOTE_ROOT}/config/release_config.json"

#: 关键文件：逻辑名 -> (远端相对路径, 包内成员名)。顺序固定，便于复检与日志对齐。
KEY_FILES: dict[str, tuple[str, str]] = {
    "python": ("python/bin/python", f"{INNER_PREFIX}python/bin/python"),
    "xarmcore": ("xarmcore/xarmcore", f"{INNER_PREFIX}xarmcore/xarmcore"),
    "xarmdaemon": ("xarmdaemon/xarmdaemon", f"{INNER_PREFIX}xarmdaemon/xarmdaemon"),
    "xarmjedi": ("xarmjedi/xarm_jedi.py", f"{INNER_PREFIX}xarmjedi/xarm_jedi.py"),
}

__all__ = [
    "INNER_PREFIX",
    "KEY_FILES",
    "REMOTE_BACKUP_DIR",
    "REMOTE_LOG_PATH",
    "REMOTE_RELEASE_CONFIG",
    "REMOTE_ROOT",
    "REMOTE_SCRIPT_PATH",
    "REMOTE_SOFTWARE_DIR",
    "REMOTE_UPLOAD_DIR",
]
