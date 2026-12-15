"""生产组合根。

``XarmUpgrader`` 与诊断脚本共用这里的批次装配，不复制 ``PreflightService`` /
``DeviceUpgradeRunner`` 的组合；本模块不依赖 ``upgrader``，避免循环导入。
"""

from __future__ import annotations

from xarm_upgrader.application.batch_manager import BatchManager
from xarm_upgrader.application.device_upgrade_runner import DeviceUpgradeRunner
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.application.reboot_service import RebootService
from xarm_upgrader.application.result_service import ResultService
from xarm_upgrader.application.upgrade_orchestrator import UpgradeOrchestrator
from xarm_upgrader.application.verification_service import VerificationService
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.infrastructure.logging import LoggingProgressReporter
from xarm_upgrader.progress import ProgressReporter
from xarm_upgrader.upgrades.registry import create_upgraders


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


__all__ = ["build_batch_manager"]
