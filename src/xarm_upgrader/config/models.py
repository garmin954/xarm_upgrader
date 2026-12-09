"""Validated, immutable configuration model."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from xarm_upgrader.domain.enums.device import ArmModel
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
    #: 临时允许进入升级流程的额外 1305 机型；默认空，正式组合仍是
    #: XS1305 + DG1000。只放宽机型门禁，不跳过 SN/控制器/架构校验。
    allow_arm_models: frozenset[ArmModel] = frozenset()
    #: 受控的预检 CO0 辅助：默认关闭。开启后，生产预检在读取身份前把
    #: CO0 置高、身份读取后拉低再拉高，以便读取 servo/end_io 版本；
    #: 只写可逆数字输出，不使能电机、不发送运动命令。详见
    #: docs/UPGRADE_FLOW.md §9。
    preflight_co0: bool = False


@dataclass(frozen=True, slots=True)
class PathsConfig:
    """Local resource roots from the ``[Paths]`` section."""

    package_root: Path
    flash_tool_dir: Path


@dataclass(frozen=True, slots=True)
class SshConfig:
    """SSH 连接设置。

    密码**不在配置里**，也不来自环境变量：两代固件的固定密码集中在
    ``infrastructure/ssh/credentials.py``。配置只决定端口与用户名。
    配置加载器仍会拒绝 ``password`` / ``secret`` 等键，防止密码混进
    会被分发或提交的配置文件。
    """

    port: int = 22
    username: str = "uf"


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
