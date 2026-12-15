"""生产组合根。

``XarmUpgrader`` 与诊断脚本共用这里的批次装配，不复制 ``PreflightService`` /
``DeviceUpgradeRunner`` 的组合；本模块不依赖 ``upgrader``，避免循环导入。
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from xarm_upgrader.application.batch_manager import BatchManager
from xarm_upgrader.application.device_upgrade_runner import DeviceUpgradeRunner
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.application.reboot_service import RebootService
from xarm_upgrader.application.result_service import ResultService
from xarm_upgrader.application.upgrade_orchestrator import UpgradeOrchestrator
from xarm_upgrader.application.verification_service import VerificationService
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.infrastructure.logging import LoggingProgressReporter
from xarm_upgrader.infrastructure.logging.run_output import LogSource
from xarm_upgrader.progress import ProgressReporter
from xarm_upgrader.upgrades.registry import create_upgraders

if TYPE_CHECKING:
    from xarm_upgrader.upgrader import XarmUpgrader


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


def build_xarm_upgrader(
    ips: Sequence[str] | str | None = None,
    config: AppConfig | str | Path | None = None,
    log: LogSource = None,
    ip_file: str | Path | None = None,
    *,
    project_root: str | Path | None = None,
    factory: DeviceFactory | None = None,
) -> XarmUpgrader:
    """组合 ``XarmUpgrader``；设备工厂 seam 只在本组合点注入。

    公开构造接口不接受 ``factory``；诊断脚本与测试通过此处替换设备适配器，
    不修改模块级名称，也不绕过任何校验。
    """
    from xarm_upgrader.upgrader import XarmUpgrader

    return XarmUpgrader._from_composition(
        ips,
        config,
        log,
        ip_file,
        project_root=project_root,
        factory=factory,
    )


__all__ = ["build_batch_manager", "build_xarm_upgrader"]
