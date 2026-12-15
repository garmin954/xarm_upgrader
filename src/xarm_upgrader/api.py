"""对外 Python API。

库调用方拿到结构化结果；错误以 ``UpgradeAbort`` 派生的类型异常抛出。
本模块不配置全局日志，日志由 CLI 或调用方负责。
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from xarm_upgrader.application.batch_manager import BatchManager
from xarm_upgrader.application.current_versions_command import (
    CurrentVersionsCommand,
    CurrentVersionsResult,
)
from xarm_upgrader.application.device_upgrade_runner import DeviceUpgradeRunner
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.application.reboot_command import RebootCommand, RebootCommandResult
from xarm_upgrader.application.reboot_service import RebootService
from xarm_upgrader.application.result_service import ResultService
from xarm_upgrader.application.unlock_command import (
    LockRemovalConfirmation,
    UnlockCommand,
    UnlockCommandResult,
)
from xarm_upgrader.application.upgrade_orchestrator import UpgradeOrchestrator
from xarm_upgrader.application.verification_service import VerificationService
from xarm_upgrader.config.ips import select_target_ips
from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.config.store import (
    get_config_items as get_config_items,
)
from xarm_upgrader.config.store import (
    get_target_versions as get_target_versions,
)
from xarm_upgrader.config.store import (
    set_config_item as set_config_item,
)
from xarm_upgrader.config.store import (
    set_config_items as set_config_items,
)
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.exceptions import ConfigurationError
from xarm_upgrader.domain.models.results import BatchResult
from xarm_upgrader.infrastructure.logging import LoggingProgressReporter
from xarm_upgrader.progress import ProgressReporter
from xarm_upgrader.upgrades.registry import create_upgraders
from xarm_upgrader.utils.paths import resolve_input_path


def run_upgrade(
    ips: Sequence[str] | str | None = None,
    *,
    ip_file: str | Path | None = None,
    config_path: str | Path = DEFAULT_CONFIG_PATH,
    project_root: str | Path | None = None,
    config: AppConfig | None = None,
    cancellation: CancellationCheck | None = None,
    factory: DeviceFactory | None = None,
    reporter: ProgressReporter | None = None,
) -> BatchResult:
    """串行执行升级批次；单台失败记录在结果中，不向外抛。"""
    app_config = config or load_config(config_path, project_root=project_root)
    targets = _resolve_targets(app_config, ips, ip_file)
    request = BatchRequest(ips=targets, config=app_config)
    # 本地预检必须在任何设备连接之前完成：缺包、坏包或包自述版本不一致
    # 不应等到连接设备才发现。
    PreflightService().validate_local_resources(app_config)
    return build_batch_manager(factory, reporter=reporter).run(request, cancellation=cancellation)


def reboot_controllers(
    ips: Sequence[str] | str | None = None,
    *,
    ip_file: str | Path | None = None,
    config_path: str | Path = DEFAULT_CONFIG_PATH,
    project_root: str | Path | None = None,
    config: AppConfig | None = None,
    cancellation: CancellationCheck | None = None,
    factory: DeviceFactory | None = None,
    reporter: ProgressReporter | None = None,
) -> RebootCommandResult:
    """逐台重启控制器，并等待其重新可达。

    复用升级的架构、身份和版本校验，但不解析升级包；校验通过后取锁，
    每台只下发一次 ``sudo reboot``。``ips`` 与 ``ip_file`` 必须显式提供。
    """
    if ips is None and ip_file is None:
        raise ConfigurationError(
            "reboot_controllers requires explicit ips or ip_file; refusing to "
            "reboot the default IP file implicitly",
            stage="targets",
        )
    app_config = config or load_config(config_path, project_root=project_root)
    targets = _resolve_targets(app_config, ips, ip_file)
    reporter = reporter or LoggingProgressReporter()
    command = RebootCommand(
        factory or XArmControllerFactory(reporter=reporter),
        reporter=reporter,
    )
    return command.run(targets, app_config, cancellation=cancellation)


def unlock_controllers(
    ips: Sequence[str] | str | None = None,
    *,
    ip_file: str | Path | None = None,
    config_path: str | Path = DEFAULT_CONFIG_PATH,
    project_root: str | Path | None = None,
    config: AppConfig | None = None,
    confirm: LockRemovalConfirmation | None = None,
    cancellation: CancellationCheck | None = None,
    factory: DeviceFactory | None = None,
    reporter: ProgressReporter | None = None,
) -> UnlockCommandResult:
    """逐台检查设备锁；仅当 ``confirm(record)`` 返回真时删除本机 ``STALE`` 锁。

    ``HELD``、``FOREIGN``、``UNREADABLE`` 一律拒绝删除。与重启命令一样需要
    显式目标，且先完成架构、身份和版本校验。
    """
    if ips is None and ip_file is None:
        raise ConfigurationError(
            "unlock_controllers requires explicit ips or ip_file; refusing to "
            "inspect or remove locks on the default IP file implicitly",
            stage="targets",
        )
    app_config = config or load_config(config_path, project_root=project_root)
    targets = _resolve_targets(app_config, ips, ip_file)
    reporter = reporter or LoggingProgressReporter()
    command = UnlockCommand(
        factory or XArmControllerFactory(reporter=reporter),
        reporter=reporter,
    )
    return command.run(targets, app_config, confirm=confirm, cancellation=cancellation)


def get_current_versions(
    ips: Sequence[str] | str | None = None,
    *,
    ip_file: str | Path | None = None,
    config_path: str | Path = DEFAULT_CONFIG_PATH,
    project_root: str | Path | None = None,
    config: AppConfig | None = None,
    allow_temporary_enable: bool = False,
    cancellation: CancellationCheck | None = None,
    factory: DeviceFactory | None = None,
    reporter: ProgressReporter | None = None,
) -> CurrentVersionsResult:
    """逐台读取当前六类版本。

    默认只读；仅当调用方显式传入 ``allow_temporary_enable=True`` 时，
    读取 servo/end_io 失败后才允许临时置高 CO0、使能机械臂并在返回前
    自动恢复。目标必须显式提供，不会隐式读取默认 IP 文件。
    """
    if ips is None and ip_file is None:
        raise ConfigurationError(
            "get_current_versions requires explicit ips or ip_file; refusing to "
            "inspect the default IP file implicitly",
            stage="targets",
        )
    app_config = config or load_config(config_path, project_root=project_root)
    targets = _resolve_targets(app_config, ips, ip_file)
    reporter = reporter or LoggingProgressReporter()
    command = CurrentVersionsCommand(
        factory or XArmControllerFactory(reporter=reporter),
        reporter=reporter,
    )
    return command.run(
        targets,
        app_config,
        allow_temporary_enable=allow_temporary_enable,
        cancellation=cancellation,
    )


def build_batch_manager(
    factory: DeviceFactory | None = None,
    *,
    reporter: ProgressReporter | None = None,
) -> BatchManager:
    """按生产依赖装配批次管理器；诊断脚本可替换 ``factory``，不改变门禁。"""
    # 组合根统一选择一个日志落点，再注入所有协作者；Application/Device/
    # Upgrade 层不再各自导入 infrastructure.logging。
    reporter = reporter or LoggingProgressReporter()
    results = ResultService()
    orchestrator = UpgradeOrchestrator(
        preflight=PreflightService(reporter=reporter),
        runner=DeviceUpgradeRunner(create_upgraders(reporter), reporter=reporter),
        reboot=RebootService(reporter=reporter),
        verification=VerificationService(reporter=reporter),
        results=results,
        reporter=reporter,
    )
    return BatchManager(
        factory or XArmControllerFactory(reporter=reporter),
        orchestrator,
        results=results,
        reporter=reporter,
    )


def _resolve_targets(
    app_config: AppConfig,
    ips: Sequence[str] | str | None,
    ip_file: str | Path | None,
) -> tuple[str, ...]:
    """解析显式 IP / IP 文件 / 默认文件，返回串行目标列表。"""
    explicit_ips: Sequence[str] | None = (ips,) if isinstance(ips, str) else ips
    target_file = (
        resolve_input_path(app_config.root, ip_file)
        if ip_file is not None
        else app_config.common.ip_file
    )
    targets = select_target_ips(explicit_ips, target_file)
    if not targets:
        raise ConfigurationError(
            f"no target IP addresses were found in {target_file}",
            stage="targets",
        )
    return targets
