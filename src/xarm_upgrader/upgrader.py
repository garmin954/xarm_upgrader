"""状态化公开门面类 ``XarmUpgrader``。

把目标 IP、配置、日志/进度输出与各操作的构造收敛到对象实例中，
避免调用方重复编排；诊断脚本仍复用 ``operations.build_batch_manager``
作为共享组合根。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from xarm_upgrader.application.current_versions_command import CurrentVersionsCommand
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.application.reboot_command import RebootCommand
from xarm_upgrader.application.unlock_command import (
    LockRemovalConfirmation,
    UnlockCommand,
)
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.config.state import ConfigState
from xarm_upgrader.config.store import ConfigSections, ConfigValue
from xarm_upgrader.config.targets import TargetPolicy
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.infrastructure.logging.run_output import LogSource, RunOutput
from xarm_upgrader.operations import build_batch_manager
from xarm_upgrader.progress import ProgressReporter
from xarm_upgrader.results import (
    BatchResult,
    CurrentVersionsResult,
    RebootCommandResult,
    UnlockCommandResult,
)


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
    ) -> None:
        """加载配置与初始目标；目标优先级为显式 ips > ip_file > 空。"""
        self._set_up(
            ips,
            config,
            log,
            ip_file,
            project_root=project_root,
            device_factory=None,
        )

    @classmethod
    def _from_composition(
        cls,
        ips: Sequence[str] | str | None = None,
        config: AppConfig | str | Path | None = None,
        log: LogSource = None,
        ip_file: str | Path | None = None,
        *,
        project_root: str | Path | None = None,
        factory: DeviceFactory | None = None,
    ) -> XarmUpgrader:
        """内部组合入口：由 ``operations.build_xarm_upgrader()`` 注入设备适配器。"""
        instance = cls.__new__(cls)
        instance._set_up(
            ips,
            config,
            log,
            ip_file,
            project_root=project_root,
            device_factory=factory,
        )
        return instance

    def _set_up(
        self,
        ips: Sequence[str] | str | None,
        config: AppConfig | str | Path | None,
        log: LogSource,
        ip_file: str | Path | None,
        *,
        project_root: str | Path | None,
        device_factory: DeviceFactory | None,
    ) -> None:
        self._config_state = ConfigState.load(config, project_root=project_root)
        self._factory = device_factory
        self._targets = TargetPolicy(self._config_state.config).held(
            ips=ips,
            ip_file=ip_file,
        )
        self._output = RunOutput(log, base_dir=self._config_state.root)

    @property
    def config(self) -> AppConfig:
        """当前持有的已校验配置。"""
        return self._config_state.config

    @property
    def ips(self) -> tuple[str, ...]:
        """当前持有的目标 IP（规范化并去重，保留顺序）。"""
        return self._targets.ips

    @property
    def ip_file(self) -> Path | None:
        """构造时记录的 IP 文件路径；未提供时为 ``None``。"""
        return self._targets.ip_file

    def add_ip(self, ip: str) -> None:
        """向内存目标列表追加一个 IPv4 地址；重复地址不重复添加。"""
        self._targets.add(ip)

    def run(
        self,
        ips: Sequence[str] | str | None = None,
        *,
        cancellation: CancellationCheck | None = None,
        skip_controller_reboot: bool = False,
    ) -> BatchResult:
        """执行升级批次；不传 ``ips`` 时使用对象持有的全部目标。

        ``skip_controller_reboot=True`` 时跳过全部模块成功后的控制器整机重启，
        但仍执行最终版本复检与复检后清理；默认保持生产流程最多重启一次。
        """
        targets = self._targets.select(ips)
        request = BatchRequest(
            ips=targets,
            config=self.config,
            skip_controller_reboot=skip_controller_reboot,
        )
        with self._output.open() as output:
            # 本地预检必须在任何设备连接之前完成：缺包、坏包或包自述版本不一致
            # 不应等到连接设备才发现。
            PreflightService().validate_local_resources(self.config)
            return build_batch_manager(self._factory, reporter=output.reporter).run(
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
        targets = self._targets.select(ips)
        with self._output.open() as output:
            command = RebootCommand(
                self._command_factory(output.reporter),
                reporter=output.reporter,
            )
            return command.run(targets, self.config, cancellation=cancellation)

    def unlock(
        self,
        ips: Sequence[str] | str | None = None,
        *,
        confirm: LockRemovalConfirmation | None = None,
        cancellation: CancellationCheck | None = None,
    ) -> UnlockCommandResult:
        """检查设备锁；参数为空时处理全部目标，删除 STALE 锁仍需 confirm。"""
        targets = self._targets.select(ips)
        with self._output.open() as output:
            command = UnlockCommand(
                self._command_factory(output.reporter),
                reporter=output.reporter,
            )
            return command.run(
                targets,
                self.config,
                confirm=confirm,
                cancellation=cancellation,
            )

    def get_current_versions(
        self,
        ips: Sequence[str] | str | None = None,
        *,
        allow_temporary_co0_high: bool = False,
        cancellation: CancellationCheck | None = None,
    ) -> CurrentVersionsResult:
        """读取当前版本；参数为空时处理全部目标。

        默认只读；``allow_temporary_co0_high=True`` 时，仅当直接读取失败才获取设备锁、
        临时置高 CO0 重读，并在返回前恢复 CO0 原值；不使能机械臂。
        """
        targets = self._targets.select(ips)
        with self._output.open() as output:
            command = CurrentVersionsCommand(
                self._command_factory(output.reporter),
                reporter=output.reporter,
            )
            return command.run(
                targets,
                self.config,
                allow_temporary_co0_high=allow_temporary_co0_high,
                cancellation=cancellation,
            )

    def get_target_versions(self) -> dict[str, str]:
        """返回当前持有配置 ``[Versions]`` 中按模块名索引的目标版本。"""
        return self._config_state.target_versions()

    def get_config_items(self) -> ConfigSections:
        """读取当前配置文件的全部配置项。"""
        return self._config_state.get_items()

    def set_config_item(
        self,
        section: str,
        key: str,
        value: ConfigValue,
    ) -> ConfigSections:
        """更新一个配置项并切换到写后校验的配置快照。"""
        return self._config_state.set_item(section, key, value)

    def set_config_items(
        self,
        updates: Mapping[str, Mapping[str, ConfigValue]],
    ) -> ConfigSections:
        """事务式更新多个配置项并切换到写后校验的配置快照。"""
        return self._config_state.set_items(updates)

    def _command_factory(self, reporter: ProgressReporter) -> DeviceFactory:
        """为单次命令选择设备工厂；调用方注入时优先使用。"""
        return self._factory or XArmControllerFactory(reporter=reporter)


__all__ = ["LogSource", "XarmUpgrader"]
