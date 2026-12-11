"""Public Python API.

Library callers receive a structured result and must handle typed
``UpgradeError`` / ``UpgradeCancelled`` exceptions (both derive from
``UpgradeAbort``). The API does not configure global logging; the CLI does
that.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from xarm_upgrader.application.batch_manager import BatchManager
from xarm_upgrader.application.device_upgrade_runner import DeviceUpgradeRunner
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.application.reboot_service import RebootService
from xarm_upgrader.application.result_service import ResultService
from xarm_upgrader.application.upgrade_orchestrator import UpgradeOrchestrator
from xarm_upgrader.application.verification_service import VerificationService
from xarm_upgrader.config.ips import select_target_ips
from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config
from xarm_upgrader.config.models import AppConfig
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
    """Run the configured serial upgrade batch.

    ``ips`` takes precedence over ``ip_file``. When neither is supplied, the
    IP file from configuration is used. All configuration and target validation
    happens before the batch manager is invoked.

    ``cancellation`` is an optional read-only cancel view. Library callers may
    pass their own token; the CLI installs a SIGINT handler and passes the
    token here. Cancelling never kills an in-flight remote flash — it is only
    observed at the safe boundaries defined by the application layer.

    ``factory`` 默认是真实 ``XArmControllerFactory``。它只用于测试台注入
    会话包装（例如 H11 在预检身份读取后重新打开 CO0 读版本窗口），不改变
    任何身份、版本、包或写操作门禁。

    ``reporter`` 允许库调用方接管进度日志；缺省使用包 logger。CLI 会传入
    ``logging_run()`` 句柄的 reporter，使日志 handler 的生命周期与本次运行
    绑定。
    """
    app_config = config or load_config(config_path, project_root=project_root)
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
    request = BatchRequest(ips=targets, config=app_config)
    # 本地预检必须在任何设备连接之前完成：缺包、坏包或包自述版本不一致
    # 不应通过连接设备才发现（docs/CONFIGURATION.md §7）。
    PreflightService().validate_local_resources(app_config)
    return build_batch_manager(factory, reporter=reporter).run(request, cancellation=cancellation)


def build_batch_manager(
    factory: DeviceFactory | None = None,
    *,
    reporter: ProgressReporter | None = None,
) -> BatchManager:
    """按生产组合装配批次管理器。

    公开为 ``build_batch_manager`` 是为了让实机诊断脚本复用同一份装配，
    而不是各自复制一份 ``PreflightService`` / ``DeviceUpgradeRunner`` 组合。
    诊断脚本只会替换 ``factory``（例如包一层只读代理），不改变任何门禁。
    """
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
