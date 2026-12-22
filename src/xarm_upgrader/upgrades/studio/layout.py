"""Studio 安装的远端布局与关键文件清单。

远端安装目录、上传包/脚本/日志/``release_config.json`` 的位置，以及必须
存在且大小匹配的关键文件。安装器与包解析器都从这里取，避免路径重复。
``script.py`` 内路径写死、不能参数化。本模块不执行任何 I/O。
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
#: Studio 包安装后随包部署的启动脚本（包内 ``xarm/xarm_studio_start.sh``）。
REMOTE_START_SCRIPT = f"{REMOTE_ROOT}/xarm_studio_start.sh"
#: 后台启动 Studio 服务时重定向输出的诊断日志。
REMOTE_START_LOG = "/tmp/xarm_studio_start.log"
#: x86_64 控制器上的守护启动脚本与临时上传路径（参考旧生产工具）。
REMOTE_X86_DAEMON_SCRIPT = "/etc/local.d/xarmdaemon.start"
REMOTE_X86_DAEMON_TMP = "/home/uf/xarmdaemon.start.tmp"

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
    "REMOTE_START_LOG",
    "REMOTE_START_SCRIPT",
    "REMOTE_UPLOAD_DIR",
    "REMOTE_X86_DAEMON_SCRIPT",
    "REMOTE_X86_DAEMON_TMP",
]
