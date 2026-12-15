"""批次与设备失败共用的结果构造。"""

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
from xarm_upgrader.domain.models.device import DeviceInfo
from xarm_upgrader.results import (
    BatchResult,
    DeviceUpgradeResult,
    ModuleResult,
)


def utcnow() -> datetime:
    """返回带时区的当前时间，报告统一使用。"""
    return datetime.now(timezone.utc)


class ResultService:
    """构造不可变结果对象，不执行设备 I/O。"""

    def device(
        self,
        ip: str,
        state: DeviceState,
        *,
        modules: tuple[ModuleResult, ...] = (),
        error_code: ErrorCode | None = None,
        message: str | None = None,
        started_at: datetime | None = None,
        identity: DeviceInfo | None = None,
    ) -> DeviceUpgradeResult:
        return DeviceUpgradeResult(
            ip=ip,
            state=state,
            modules=modules,
            error_code=error_code,
            message=message,
            started_at=started_at or utcnow(),
            finished_at=utcnow(),
            arm_sn=None if identity is None else identity.arm_sn,
            arm_model=None if identity is None else identity.arm_model,
            controller_sn=None if identity is None else identity.controller_sn,
            controller_model=None if identity is None else identity.controller_model,
        )

    def failure_device(
        self,
        ip: str,
        error: UpgradeAbort,
        *,
        phase: FailurePhase,
        modules: tuple[ModuleResult, ...] = (),
        started_at: datetime | None = None,
        identity: DeviceInfo | None = None,
    ) -> DeviceUpgradeResult:
        """把一次预期中止统一映射成设备结果。

        状态由 ``device_state_for_failure`` 按阶段决定；取消永远优先，
        因此调用方不需要关心 ``UpgradeCancelled`` 与 ``UpgradeError``
        的捕获顺序。已读取到设备身份时一并写入结果，供操作员定位设备。
        """
        return self.device(
            ip,
            device_state_for_failure(error, phase),
            modules=modules,
            error_code=error.code,
            message=str(error),
            started_at=started_at,
            identity=identity,
        )

    def success_device(
        self,
        ip: str,
        modules: tuple[ModuleResult, ...],
        *,
        started_at: datetime | None = None,
        message: str | None = None,
        identity: DeviceInfo | None = None,
    ) -> DeviceUpgradeResult:
        return self.device(
            ip,
            DeviceState.SUCCESS,
            modules=modules,
            message=message,
            started_at=started_at,
            identity=identity,
        )

    def no_upgrade_device(
        self,
        ip: str,
        modules: tuple[ModuleResult, ...],
        *,
        started_at: datetime | None = None,
        identity: DeviceInfo | None = None,
    ) -> DeviceUpgradeResult:
        return self.device(
            ip,
            DeviceState.NO_UPGRADE_REQUIRED,
            modules=modules,
            started_at=started_at,
            identity=identity,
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
