"""经过校验的不可变配置模型。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from xarm_upgrader.domain.enums.device import ArmModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import ConfigurationError
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.policies.ordering import UPGRADE_ORDER


@dataclass(frozen=True, slots=True)
class CommonConfig:
    """``[common]`` 段的配置值。"""

    ip_file: Path
    enabled_items: tuple[UpgradeItemType, ...]
    reboot_wait_s: float
    connect_timeout_s: float
    command_timeout_s: float
    retry: int
    flash_retry: int
    log_dir: Path
    #: 未来机型的显式例外；默认空。当前正式支持 XF1305/XI1305/XS1305 +
    #: DG1000，因此这三种机型不需要它。只放宽机型门禁，不跳过
    #: SN/控制器/架构/版本/包校验。
    allow_arm_models: frozenset[ArmModel] = frozenset()
    #: 受控的预检 CO0 辅助：默认关闭。开启后，生产预检在读取身份前把
    #: CO0 置高、身份读取后拉低再拉高，以便读取 servo/end_io 版本；
    #: 只写可逆数字输出，不使能电机、不发送运动命令。
    preflight_co0: bool = False


@dataclass(frozen=True, slots=True)
class PathsConfig:
    """``[Paths]`` 段的本地资源根目录。"""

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
    """按模块索引的配置目标版本。"""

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
    """一次运行使用的完整校验配置。"""

    root: Path
    config_path: Path
    common: CommonConfig
    paths: PathsConfig
    ssh: SshConfig
    versions: VersionsConfig
    #: 配置是否来自真实文件；``load_config_text()`` 产生的内联配置不可持久化。
    file_backed: bool = True

    def target_for(self, item: UpgradeItemType) -> Version:
        return self.versions.target_for(item)

    def target_versions(self) -> dict[str, str]:
        """按固定模块顺序返回 ``[Versions]`` 的模块名到目标版本映射。"""
        return {
            item.value: self.versions.targets[item].normalized
            for item in UPGRADE_ORDER
            if item in self.versions.targets
        }


def make_targets(targets: Mapping[UpgradeItemType, Version]) -> Mapping[UpgradeItemType, Version]:
    """冻结目标版本映射，供 ``VersionsConfig`` 使用。"""
    return MappingProxyType(dict(targets))
