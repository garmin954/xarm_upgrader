"""Validated, immutable configuration model."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import ConfigurationError
from xarm_upgrader.domain.models.version import Version


@dataclass(frozen=True, slots=True)
class CommonConfig:
    """Values from the ``[common]`` section."""

    ip_file: Path
    enabled_items: tuple[UpgradeItemType, ...]
    reboot_wait_s: float
    connect_timeout_s: float
    command_timeout_s: float
    retry: int
    flash_retry: int
    log_dir: Path


@dataclass(frozen=True, slots=True)
class PathsConfig:
    """Local resource roots from the ``[Paths]`` section."""

    package_root: Path
    flash_tool_dir: Path


@dataclass(frozen=True, slots=True)
class SshConfig:
    """SSH connection settings; the password itself is never stored here.

    固件代际不同，控制器 SSH 密码也不同：

    * ``password_env``：新固件（18330 端口有 ``UFACTORY`` 服务）；
    * ``password_env_legacy``：出厂默认 / 老固件。

    运行时探测 18330 选择哪一个。两个变量都只保存**环境变量名**，
    密码值由操作员在 shell 环境中提供。
    """

    port: int = 22
    username: str = "uf"
    password_env: str = "XARM_SSH_PASSWORD"
    password_env_legacy: str = "XARM_SSH_PASSWORD_LEGACY"


@dataclass(frozen=True, slots=True)
class VersionsConfig:
    """Configured target versions keyed by module."""

    targets: Mapping[UpgradeItemType, Version]

    def target_for(self, item: UpgradeItemType) -> Version:
        try:
            return self.targets[item]
        except KeyError as exc:
            raise ConfigurationError(
                f"no target version configured for {item.value}",
                stage="configuration",
                cause=exc,
            ) from exc


@dataclass(frozen=True, slots=True)
class AppConfig:
    """Fully validated configuration for one run."""

    root: Path
    config_path: Path
    common: CommonConfig
    paths: PathsConfig
    ssh: SshConfig
    versions: VersionsConfig

    def target_for(self, item: UpgradeItemType) -> Version:
        return self.versions.target_for(item)


def make_targets(targets: Mapping[UpgradeItemType, Version]) -> Mapping[UpgradeItemType, Version]:
    """Freeze a target-version mapping for use inside ``VersionsConfig``."""
    return MappingProxyType(dict(targets))
