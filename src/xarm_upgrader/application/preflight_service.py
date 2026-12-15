"""预检入口：本地资源校验与单台设备计划装配。"""

from __future__ import annotations

import time
from collections.abc import Callable

from xarm_upgrader.application.co0_version_window import (
    CO0_VERSION_POLL_S,
    CO0_VERSION_TIMEOUT_S,
)
from xarm_upgrader.application.device_snapshot_reader import DeviceSnapshotReader
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.plan_assembler import PlanAssembler
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.exceptions import UpgradeAbort
from xarm_upgrader.domain.models.upgrade import UpgradePlan
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter
from xarm_upgrader.upgrades.package_validation import (
    LocalResourceReport,
    PackageValidator,
)


class PreflightService:
    """校验本地资源，再构建设备升级计划。

    本地校验、快照读取与计划装配分别由 ``PackageValidator``、
    ``DeviceSnapshotReader``、``PlanAssembler`` 实现；保留这两个公开方法以
    维持 CLI/API/脚本的调用契约。
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        co0_timeout_s: float = CO0_VERSION_TIMEOUT_S,
        co0_poll_s: float = CO0_VERSION_POLL_S,
        resolver: PackageValidator | None = None,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._local_validator = PackageValidator()
        self._snapshot_reader = DeviceSnapshotReader(
            clock=clock,
            sleep=sleep,
            co0_timeout_s=co0_timeout_s,
            co0_poll_s=co0_poll_s,
            reporter=reporter,
        )
        self._plan_assembler = PlanAssembler(resolver=resolver, reporter=reporter)

    def validate_local_resources(self, config: AppConfig) -> LocalResourceReport:
        """检查本地配置资源，不打开任何设备连接。"""
        return self._local_validator.validate(
            package_root=config.paths.package_root,
            enabled_items=config.common.enabled_items,
            target_for=config.target_for,
            flash_tool_dir=config.paths.flash_tool_dir,
        )

    def build_plan(self, session: DeviceSession, request: BatchRequest) -> UpgradePlan:
        """读取设备快照并装配完整计划；默认只读。"""
        snapshot = self._snapshot_reader.read(session, request.config)
        try:
            return self._plan_assembler.build(snapshot, request.config)
        except UpgradeAbort as exc:
            # 版本策略/包解析等计划装配失败时快照已包含身份，带回结果便于定位设备。
            exc.device = snapshot.device
            raise


__all__ = ["LocalResourceReport", "PreflightService"]
