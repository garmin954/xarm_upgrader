"""状态化公开门面类 ``XarmUpgrader``。

把目标 IP、配置、日志/进度输出与各操作的构造收敛到对象实例中，
避免调用方重复编排；诊断脚本仍复用 ``operations.build_batch_manager``
作为共享组合根。
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

from xarm_upgrader.application.current_versions_command import (
    CurrentVersionsCommand,
    CurrentVersionsResult,
)
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.application.reboot_command import RebootCommand, RebootCommandResult
from xarm_upgrader.application.unlock_command import (
    LockRemovalConfirmation,
    UnlockCommand,
    UnlockCommandResult,
)
from xarm_upgrader.config.ips import normalize_ip, normalize_ips, select_target_ips
from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.config.store import (
    ConfigSections,
    ConfigValue,
)
from xarm_upgrader.config.store import (
    get_config_items as _get_config_items,
)
from xarm_upgrader.config.store import (
    set_config_item as _set_config_item,
)
from xarm_upgrader.config.store import (
    set_config_items as _set_config_items,
)
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.exceptions import ConfigurationError
from xarm_upgrader.domain.models.results import BatchResult
from xarm_upgrader.domain.policies.ordering import UPGRADE_ORDER
from xarm_upgrader.infrastructure.logging import LoggingProgressReporter, logging_run
from xarm_upgrader.operations import build_batch_manager
from xarm_upgrader.progress import ProgressReporter
from xarm_upgrader.utils.paths import resolve_input_path

LogSource = logging.Logger | ProgressReporter | str | Path | None


class XarmUpgrader:
    """持有目标 IP、配置与日志设置的状态化升级器门面。"""

    def __init__(
        self,
        ips: Sequence[str] | str | None = None,
        config: AppConfig | str | Path | None = None,
        log: LogSource = None,
        ip_file: str | Path | None = None,
        *,
        project_root: str | Path | None = None,
        factory: DeviceFactory | None = None,
    ) -> None:
        """加载配置与初始目标；目标优先级为显式 ips > ip_file > 空。"""
        self._config = self._load_config(config, project_root=project_root)
        self._factory = factory
        self._ip_file = self._resolve_ip_file(ip_file)
        self._ips = self._initial_ips(ips)
        self._log_dir, self._reporter = self._resolve_log(log)

    @property
    def config(self) -> AppConfig:
        """当前持有的已校验配置。"""
        return self._config

    @property
    def ips(self) -> tuple[str, ...]:
        """当前持有的目标 IP（规范化并去重，保留顺序）。"""
        return self._ips

    @property
    def ip_file(self) -> Path | None:
        """构造时记录的 IP 文件路径；未提供时为 ``None``。"""
        return self._ip_file

    def add_ip(self, ip: str) -> None:
        """向内存目标列表追加一个 IPv4 地址；重复地址不重复添加。"""
        if not isinstance(ip, str):
            raise ConfigurationError(
                f"IP must be a string, got {type(ip).__name__}",
                stage="targets",
            )
        normalized = normalize_ip(ip)
        if normalized not in self._ips:
            self._ips = (*self._ips, normalized)

    def run(
        self,
        ips: Sequence[str] | str | None = None,
        *,
        cancellation: CancellationCheck | None = None,
    ) -> BatchResult:
        """执行升级批次；不传 ``ips`` 时使用对象持有的全部目标。"""
        targets = self._select_targets(ips)
        request = BatchRequest(ips=targets, config=self._config)
        with self._progress() as reporter:
            # 本地预检必须在任何设备连接之前完成：缺包、坏包或包自述版本不一致
            # 不应等到连接设备才发现。
            PreflightService().validate_local_resources(self._config)
            return build_batch_manager(self._factory, reporter=reporter).run(
                request,
                cancellation=cancellation,
            )

    def reboot(
        self,
        ips: Sequence[str] | str | None = None,
        *,
        cancellation: CancellationCheck | None = None,
    ) -> RebootCommandResult:
        """重启控制器；参数为空时重启对象持有的全部目标。"""
        targets = self._select_targets(ips)
        with self._progress() as reporter:
            command_reporter = self._command_reporter(reporter)
            command = RebootCommand(
                self._command_factory(command_reporter),
                reporter=command_reporter,
            )
            return command.run(targets, self._config, cancellation=cancellation)

    def unlock(
        self,
        ips: Sequence[str] | str | None = None,
        *,
        confirm: LockRemovalConfirmation | None = None,
        cancellation: CancellationCheck | None = None,
    ) -> UnlockCommandResult:
        """检查设备锁；参数为空时处理全部目标，删除 STALE 锁仍需 confirm。"""
        targets = self._select_targets(ips)
        with self._progress() as reporter:
            command_reporter = self._command_reporter(reporter)
            command = UnlockCommand(
                self._command_factory(command_reporter),
                reporter=command_reporter,
            )
            return command.run(
                targets,
                self._config,
                confirm=confirm,
                cancellation=cancellation,
            )

    def get_current_versions(
        self,
        ips: Sequence[str] | str | None = None,
        *,
        allow_temporary_enable: bool = False,
        cancellation: CancellationCheck | None = None,
    ) -> CurrentVersionsResult:
        """读取当前版本；参数为空时处理全部目标。"""
        targets = self._select_targets(ips)
        with self._progress() as reporter:
            command_reporter = self._command_reporter(reporter)
            command = CurrentVersionsCommand(
                self._command_factory(command_reporter),
                reporter=command_reporter,
            )
            return command.run(
                targets,
                self._config,
                allow_temporary_enable=allow_temporary_enable,
                cancellation=cancellation,
            )

    def get_target_versions(self) -> dict[str, str]:
        """返回当前持有配置 ``[Versions]`` 中按模块名索引的目标版本。"""
        return {
            item.value: self._config.versions.targets[item].normalized
            for item in UPGRADE_ORDER
            if item in self._config.versions.targets
        }

    def get_config_items(self) -> ConfigSections:
        """读取当前配置文件的全部配置项。"""
        return _get_config_items(
            self._config.config_path,
            project_root=self._config.root,
        )

    def set_config_item(
        self,
        section: str,
        key: str,
        value: ConfigValue,
    ) -> ConfigSections:
        """更新一个配置项并重新加载对象持有的配置。"""
        config_path = self._config.config_path
        root = self._config.root
        updated = _set_config_item(
            section,
            key,
            value,
            config_path=config_path,
            project_root=root,
        )
        self._config = load_config(config_path, project_root=root)
        return updated

    def set_config_items(
        self,
        updates: Mapping[str, Mapping[str, ConfigValue]],
    ) -> ConfigSections:
        """事务式更新多个配置项并重新加载对象持有的配置。"""
        config_path = self._config.config_path
        root = self._config.root
        updated = _set_config_items(
            updates,
            config_path=config_path,
            project_root=root,
        )
        self._config = load_config(config_path, project_root=root)
        return updated

    def _load_config(
        self,
        config: AppConfig | str | Path | None,
        *,
        project_root: str | Path | None,
    ) -> AppConfig:
        """解析构造参数中的配置对象、路径或默认配置文件。"""
        if isinstance(config, AppConfig):
            return config
        if config is None:
            return load_config(DEFAULT_CONFIG_PATH, project_root=project_root)
        if isinstance(config, (str, Path)):
            return load_config(config, project_root=project_root)
        raise ConfigurationError(
            "config must be an AppConfig, configuration path, or None, "
            f"got {type(config).__name__}",
            stage="configuration",
        )

    def _resolve_ip_file(self, ip_file: str | Path | None) -> Path | None:
        """把构造参数中的 IP 文件路径解析到配置根目录下。"""
        if ip_file is None:
            return None
        if not isinstance(ip_file, (str, Path)):
            raise ConfigurationError(
                f"ip_file must be a path, got {type(ip_file).__name__}",
                stage="targets",
            )
        return resolve_input_path(self._config.root, ip_file)

    def _initial_ips(self, ips: Sequence[str] | str | None) -> tuple[str, ...]:
        """按显式 ips > ip_file > 空 的规则解析初始目标。"""
        if ips is not None:
            normalized = normalize_ips([ips]) if isinstance(ips, str) else normalize_ips(ips)
            if normalized:
                return normalized
        if self._ip_file is not None:
            return select_target_ips(None, self._ip_file)
        return ()

    @staticmethod
    def _resolve_log(
        log: LogSource,
    ) -> tuple[Path | None, ProgressReporter | None]:
        """把 Logger / ProgressReporter / 日志目录转换为内部输出设置。"""
        if log is None:
            return None, None
        if isinstance(log, logging.Logger):
            return None, LoggingProgressReporter(logger=log)
        if isinstance(log, (str, Path)):
            if isinstance(log, str) and not log.strip():
                raise ConfigurationError("log directory must not be empty", stage="logging")
            return Path(log), None
        if callable(getattr(log, "for_device", None)):
            return None, log
        raise ConfigurationError(
            "log must be a logging.Logger, ProgressReporter, log directory path, or None, "
            f"got {type(log).__name__}",
            stage="logging",
        )

    @contextmanager
    def _progress(self) -> Iterator[ProgressReporter | None]:
        """按需为单次操作挂载日志目录 handler 或传递已有进度输出。"""
        if self._log_dir is None:
            yield self._reporter
            return
        log_dir = self._log_dir
        if not log_dir.is_absolute():
            log_dir = (self._config.root / log_dir).resolve(strict=False)
        with logging_run(log_dir) as run:
            yield run.reporter

    @staticmethod
    def _command_reporter(reporter: ProgressReporter | None) -> ProgressReporter:
        """为单次命令选择进度输出；未注入时使用默认日志实现。"""
        return reporter or LoggingProgressReporter()

    def _command_factory(self, reporter: ProgressReporter) -> DeviceFactory:
        """为单次命令选择设备工厂；调用方注入时优先使用。"""
        return self._factory or XArmControllerFactory(reporter=reporter)

    def _select_targets(
        self,
        ips: Sequence[str] | str | None,
    ) -> tuple[str, ...]:
        """选择本次操作目标；显式参数为空时回退到对象持有的全部目标。"""
        if ips is None:
            selected = self._ips
        elif isinstance(ips, str):
            selected = () if not ips.strip() else normalize_ips([ips])
        else:
            values = tuple(ips)
            selected = self._ips if not values else normalize_ips(values)
        if not selected:
            if self._ip_file is not None and not self._ips:
                raise ConfigurationError(
                    f"no target IP addresses were found in {self._ip_file}",
                    stage="targets",
                )
            raise ConfigurationError(
                "no target IPs configured; pass ips or call add_ip() first",
                stage="targets",
            )
        return selected


__all__ = ["LogSource", "XarmUpgrader"]
