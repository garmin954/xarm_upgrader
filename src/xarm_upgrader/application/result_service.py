"""Result construction shared by batch and device failures."""

from __future__ import annotations

from datetime import datetime, timezone

from xarm_upgrader.application.failure_policy import (
    FailurePhase,
    device_state_for_failure,
)
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import UpgradeAbort
from xarm_upgrader.domain.models.results import (
    BatchResult,
    DeviceUpgradeResult,
    ModuleResult,
)


def utcnow() -> datetime:
    """Timezone-aware clock used consistently in reports."""
    return datetime.now(timezone.utc)


class ResultService:
    """Build immutable result objects without performing device I/O."""

    def device(
        self,
        ip: str,
        state: DeviceState,
        *,
        modules: tuple[ModuleResult, ...] = (),
        error_code: ErrorCode | None = None,
        message: str | None = None,
        started_at: datetime | None = None,
    ) -> DeviceUpgradeResult:
        return DeviceUpgradeResult(
            ip=ip,
            state=state,
            modules=modules,
            error_code=error_code,
            message=message,
            started_at=started_at or utcnow(),
            finished_at=utcnow(),
        )

    def failure_device(
        self,
        ip: str,
        error: UpgradeAbort,
        *,
        phase: FailurePhase,
        modules: tuple[ModuleResult, ...] = (),
        started_at: datetime | None = None,
    ) -> DeviceUpgradeResult:
        """把一次预期中止统一映射成设备结果。

        状态由 ``device_state_for_failure`` 按阶段决定；取消永远优先，
        因此调用方不需要关心 ``UpgradeCancelled`` 与 ``UpgradeError``
        的捕获顺序。
        """
        return self.device(
            ip,
            device_state_for_failure(error, phase),
            modules=modules,
            error_code=error.code,
            message=str(error),
            started_at=started_at,
        )

    def success_device(
        self,
        ip: str,
        modules: tuple[ModuleResult, ...],
        *,
        started_at: datetime | None = None,
        message: str | None = None,
    ) -> DeviceUpgradeResult:
        return self.device(
            ip,
            DeviceState.SUCCESS,
            modules=modules,
            message=message,
            started_at=started_at,
        )

    def no_upgrade_device(
        self,
        ip: str,
        modules: tuple[ModuleResult, ...],
        *,
        started_at: datetime | None = None,
    ) -> DeviceUpgradeResult:
        return self.device(
            ip,
            DeviceState.NO_UPGRADE_REQUIRED,
            modules=modules,
            started_at=started_at,
        )

    def unplanned_modules(
        self,
        config: AppConfig,
        *,
        message: str,
    ) -> tuple[ModuleResult, ...]:
        """在计划尚未生成时，用配置中的启用模块构造占位结果。

        预检失败、工厂打开失败等场景还没有 ``UpgradePlan``，但操作员仍需
        看到"本来准备升级哪些模块、目标版本是什么"。这些模块统一记为
        ``PENDING``，不伪造 SKIPPED/FAILED 等实际未获得的状态。
        """
        return tuple(
            ModuleResult(
                item=item,
                state=ModuleState.PENDING,
                target_version=config.target_for(item),
                message=message,
            )
            for item in config.common.enabled_items
        )

    def batch(
        self,
        devices: tuple[DeviceUpgradeResult, ...],
        *,
        started_at: datetime,
        finished_at: datetime,
        warnings: tuple[str, ...] = (),
        cancelled: bool = False,
    ) -> BatchResult:
        return BatchResult(
            devices=devices,
            started_at=started_at,
            finished_at=finished_at,
            warnings=warnings,
            cancelled=cancelled,
        )
