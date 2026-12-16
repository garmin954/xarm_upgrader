"""配置加载与目标选择。"""

from xarm_upgrader.config.constants import COMMAND_TIMEOUT_S, FLASH_RETRY
from xarm_upgrader.config.ips import (
    normalize_ip,
    normalize_ips,
    parse_ip_file,
    select_target_ips,
)
from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config
from xarm_upgrader.config.models import (
    AppConfig,
    CommonConfig,
    PathsConfig,
    SshConfig,
    VersionsConfig,
)

__all__ = [
    "COMMAND_TIMEOUT_S",
    "DEFAULT_CONFIG_PATH",
    "FLASH_RETRY",
    "AppConfig",
    "CommonConfig",
    "PathsConfig",
    "SshConfig",
    "VersionsConfig",
    "load_config",
    "normalize_ip",
    "normalize_ips",
    "parse_ip_file",
    "select_target_ips",
]
