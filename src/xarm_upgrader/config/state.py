"""配置状态 owner：统一持有配置快照、持久化与派生查询。"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.config.store import (
    ConfigSections,
    ConfigValue,
    apply_config_updates,
    get_config_items,
)
from xarm_upgrader.domain.exceptions import ConfigurationError


class ConfigState:
    """同时管理当前配置快照与配置文件读写。

    配置更新成功写回文件后，快照直接切换到本次校验过的配置对象，避免
    “文件已写、内存快照仍是旧值”或“半更新”状态；内联配置
    （``load_config_text()``）没有持久化文件，读写配置项时明确拒绝。
    """

    def __init__(self, config: AppConfig) -> None:
        self._config = config

    @classmethod
    def load(
        cls,
        config: AppConfig | str | Path | None,
        *,
        project_root: str | Path | None = None,
    ) -> ConfigState:
        """解析构造参数中的配置对象、路径或默认配置文件。"""
        if isinstance(config, AppConfig):
            return cls(config)
        if config is None:
            return cls(load_config(DEFAULT_CONFIG_PATH, project_root=project_root))
        if isinstance(config, (str, Path)):
            return cls(load_config(config, project_root=project_root))
        raise ConfigurationError(
            "config must be an AppConfig, configuration path, or None, "
            f"got {type(config).__name__}",
            stage="configuration",
        )

    @property
    def config(self) -> AppConfig:
        """当前已校验配置快照。"""
        return self._config

    @property
    def root(self) -> Path:
        """配置路径解析使用的项目根目录。"""
        return self._config.root

    @property
    def file_backed(self) -> bool:
        """当前配置是否来自真实配置文件。"""
        return self._config.file_backed

    def target_versions(self) -> dict[str, str]:
        """按固定模块顺序返回当前快照中的目标版本。"""
        return self._config.target_versions()

    def get_items(self) -> ConfigSections:
        """读取当前配置文件全部原始配置项。"""
        self._require_file_backed()
        return get_config_items(
            self._config.config_path,
            project_root=self._config.root,
        )

    def set_item(self, section: str, key: str, value: ConfigValue) -> ConfigSections:
        """更新一个配置项，并把快照切换到写后校验结果。"""
        return self.set_items({section: {key: value}})

    def set_items(
        self,
        updates: Mapping[str, Mapping[str, ConfigValue]],
    ) -> ConfigSections:
        """事务式更新多个配置项，并把快照切换到写后校验结果。"""
        self._require_file_backed()
        sections, snapshot = apply_config_updates(
            updates,
            config_path=self._config.config_path,
            project_root=self._config.root,
        )
        self._config = snapshot
        return sections

    def _require_file_backed(self) -> None:
        if not self._config.file_backed:
            raise ConfigurationError(
                "inline configuration is not backed by a configuration file; "
                "configuration items cannot be read or persisted",
                stage="configuration",
            )


__all__ = ["ConfigState"]
