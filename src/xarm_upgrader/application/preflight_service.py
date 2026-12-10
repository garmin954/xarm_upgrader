"""Preflight facade: local resource checks and device plan construction."""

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
from xarm_upgrader.application.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.models.upgrade import UpgradePlan
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.upgrades.local_validation import (
    LocalPackageValidator,
    LocalResourceReport,
)
from xarm_upgrader.upgrades.resolver import PackageResolver


class PreflightService:
    """Validate local resources, then build a per-device plan.

    这是兼容 facade：本地校验、设备快照读取和计划装配分别由
    ``LocalPackageValidator``、``DeviceSnapshotReader``、``PlanAssembler``
    实现。保留两个公开方法是为了不改变 CLI/API/脚本的调用契约。
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        co0_timeout_s: float = CO0_VERSION_TIMEOUT_S,
        co0_poll_s: float = CO0_VERSION_POLL_S,
        resolver: PackageResolver | None = None,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._local_validator = LocalPackageValidator()
        self._snapshot_reader = DeviceSnapshotReader(
            clock=clock,
            sleep=sleep,
            co0_timeout_s=co0_timeout_s,
            co0_poll_s=co0_poll_s,
            reporter=reporter,
        )
        self._plan_assembler = PlanAssembler(resolver=resolver, reporter=reporter)

    def validate_local_resources(self, config: AppConfig) -> LocalResourceReport:
        """Check local config resources without opening any device connection."""
        return self._local_validator.validate(
            package_root=config.paths.package_root,
            enabled_items=config.common.enabled_items,
            target_for=config.target_for,
            flash_tool_dir=config.paths.flash_tool_dir,
        )

    def build_plan(self, session: DeviceSession, request: BatchRequest) -> UpgradePlan:
        """读取设备快照并装配完整计划；默认只读。"""
        snapshot = self._snapshot_reader.read(session, request.config)
        return self._plan_assembler.build(snapshot, request.config)


__all__ = ["LocalResourceReport", "PreflightService"]
