"""Configuration loading and target selection."""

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
    "DEFAULT_CONFIG_PATH",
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
