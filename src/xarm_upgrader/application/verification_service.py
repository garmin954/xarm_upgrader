"""重启后重新连接并复检六类版本。

不接受重启前的任何缓存值。启用的模块（含正常跳过）复检值必须等于目标
版本；禁用模块只记录。任一启用模块不匹配即为该模块 ``FAILED``，设备最终
状态由编排层记为 ``FAILED``。
"""

from __future__ import annotations

import time
from collections.abc import Callable

from xarm_upgrader.application.co0_version_window import (
    CO0_VERSION_POLL_S,
    CO0_VERSION_TIMEOUT_S,
    Co0VersionWindow,
)
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import UpgradeError
from xarm_upgrader.domain.models.device import AxisVersion, DeviceVersions
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.policies.ordering import UPGRADE_ORDER
from xarm_upgrader.domain.ports import VerificationOutputControl, VersionReadSession
from xarm_upgrader.progress import (
    DEFAULT_PROGRESS_REPORTER,
    ProgressEvent,
    ProgressLogger,
    ProgressReporter,
)
from xarm_upgrader.results import ModuleResult


class VerificationService:
    """重新连接后复检每个启用模块的版本。"""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        co0_timeout_s: float = CO0_VERSION_TIMEOUT_S,
        co0_poll_s: float = CO0_VERSION_POLL_S,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._clock = clock
        self._sleep = sleep
        self._co0_timeout_s = co0_timeout_s
        self._co0_poll_s = co0_poll_s
        self._reporter = reporter

    def verify(
        self,
        session: VersionReadSession,
        plan: UpgradePlan,
        *,
        output_control: VerificationOutputControl | None = None,
    ) -> tuple[ModuleResult, ...]:
        """按固定顺序复检六类版本。

        Studio 启用时用 ``read_strict_versions()``（读不到不能当作“无需升级”）；
        禁用时用 ``read_versions()``，避免一个禁用模块读取失败拖垮整台设备。

        首次读取失败且计划包含 servo/end_io 时，若有 ``output_control``，临时
        置高 CO0 并在限时内重试只读版本，结束后恢复；不使能电机、不发送运动
        命令。
        """
        versions = self._read_versions_with_co0(session, plan, output_control)
        ip = session.ip
        results: list[ModuleResult] = []
        for item in UPGRADE_ORDER:
            planned = _planned_item(plan, item)
            if item is UpgradeItemType.SERVO:
                result = _verify_servo(planned, versions, axis_count=plan.device.axis_count)
            else:
                result = _verify_single(item, planned, versions)
            _log_verify_result(self._reporter.for_device(ip, item.value), result)
            results.append(result)
        return tuple(results)

    def _read_versions_with_co0(
        self,
        session: VersionReadSession,
        plan: UpgradePlan,
        output_control: VerificationOutputControl | None,
    ) -> DeviceVersions:
        """先直接读；读不到 servo/end_io 时临时置高 CO0 再试。"""
        try:
            return self._read_versions(session, plan)
        except UpgradeError as first_error:
            if not self._use_co0(plan, output_control):
                raise
            assert output_control is not None  # _use_co0 已保证
            ip = session.ip
            self._reporter.for_device(ip, "verification").info(
                "version read failed; setting CO0 high and retrying without "
                "enabling the arm (first error: %s)",
                first_error,
            )
            # 复检使用与预检相同的 CO0 窗口；读取函数保留 Studio 的严格模式。
            with Co0VersionWindow(
                lambda: self._read_versions(session, plan),
                output_control,
                clock=self._clock,
                sleep=self._sleep,
                timeout_s=self._co0_timeout_s,
                poll_s=self._co0_poll_s,
            ) as window:
                return window.read()

    @staticmethod
    def _use_co0(
        plan: UpgradePlan,
        output_control: VerificationOutputControl | None,
    ) -> bool:
        """只有计划包含 servo/end_io 且提供了 CO0 控制时才启用该路径。"""
        if output_control is None:
            return False
        return any(
            planned.item in (UpgradeItemType.SERVO, UpgradeItemType.END_IO)
            for planned in plan.items
        )

    def _read_versions(
        self,
        session: VersionReadSession,
        plan: UpgradePlan,
    ) -> DeviceVersions:
        studio_enabled = any(planned.item is UpgradeItemType.STUDIO for planned in plan.items)
        if studio_enabled:
            return session.read_strict_versions()
        return session.read_versions()


def _log_verify_result(module_log: ProgressLogger, result: ModuleResult) -> None:
    """输出单个模块的复检结果。"""
    if result.state is ModuleState.FAILED:
        # 模块级失败记 WARNING；设备级唯一 ERROR 由批次层统一输出。
        module_log.emit(
            ProgressEvent(
                name="module.verification_failed",
                level="warning",
                item=result.item.value,
                state=result.state.value,
                error_code=None if result.error_code is None else result.error_code.value,
                detail=result.message,
            )
        )
        return
    version = result.verified_version or result.current_version
    text = "-" if version is None else version.normalized
    name = "module.verified" if result.state is ModuleState.VERIFIED else "module.unchanged"
    module_log.emit(
        ProgressEvent(
            name=name,
            item=result.item.value,
            state=result.state.value,
            detail=text,
        )
    )


def _planned_item(plan: UpgradePlan, item: UpgradeItemType) -> UpgradeItem | None:
    for planned in plan.items:
        if planned.item is item:
            return planned
    return None


def _verify_single(
    item: UpgradeItemType,
    planned: UpgradeItem | None,
    versions: DeviceVersions,
) -> ModuleResult:
    current = versions.single_item_version(item)
    if planned is None:
        return ModuleResult(
            item=item,
            state=ModuleState.SKIPPED,
            current_version=current,
            message="module is not enabled in configuration; version recorded for audit",
        )

    target = planned.target_version
    if current is None:
        return ModuleResult(
            item=item,
            state=ModuleState.FAILED,
            current_version=planned.current_version,
            target_version=target,
            error_code=ErrorCode.VERIFICATION_FAILED,
            message=f"{item.value} version could not be read after the reboot",
        )
    if not current.same_as(target):
        return ModuleResult(
            item=item,
            state=ModuleState.FAILED,
            current_version=planned.current_version,
            target_version=target,
            verified_version=current,
            error_code=ErrorCode.VERIFICATION_FAILED,
            message=(
                f"{item.value} is {current.raw} after the reboot, expected {target.normalized}"
            ),
        )
    if planned.state is ModuleState.SKIPPED:
        # 升级前它就在目标版本上；重启后仍是目标版本才算"没有意外变化"。
        return ModuleResult(
            item=item,
            state=ModuleState.SKIPPED,
            current_version=planned.current_version,
            target_version=target,
            verified_version=current,
            message="already at the target version; unchanged after the reboot",
        )
    return ModuleResult(
        item=item,
        state=ModuleState.VERIFIED,
        current_version=planned.current_version,
        target_version=target,
        verified_version=current,
    )


def _verify_servo(
    planned: UpgradeItem | None,
    versions: DeviceVersions,
    *,
    axis_count: int,
) -> ModuleResult:
    servo = versions.servo
    if planned is None:
        return ModuleResult(
            item=UpgradeItemType.SERVO,
            state=ModuleState.SKIPPED,
            message=(
                "module is not enabled in configuration; versions recorded for audit: "
                + _format_axes(servo)
            ),
            verified_axis_versions=servo,
        )

    target = planned.target_version
    unknown = {axis.axis for axis in servo}
    expected = set(range(1, axis_count + 1))
    if unknown != expected:
        return ModuleResult(
            item=UpgradeItemType.SERVO,
            state=ModuleState.FAILED,
            current_version=planned.current_version,
            target_version=target,
            error_code=ErrorCode.VERIFICATION_FAILED,
            message=(
                f"servo versions cover axes {sorted(unknown)} but the device reports "
                f"axes {sorted(expected)}"
            ),
            current_axis_versions=planned.axis_versions,
            verified_axis_versions=servo,
        )
    mismatched = [axis for axis in servo if not axis.version.same_as(target)]
    if mismatched:
        detail = ", ".join(f"axis {axis.axis}={axis.version.raw}" for axis in mismatched)
        return ModuleResult(
            item=UpgradeItemType.SERVO,
            state=ModuleState.FAILED,
            current_version=planned.current_version,
            target_version=target,
            error_code=ErrorCode.VERIFICATION_FAILED,
            message=(f"servo axes {detail}; expected {target.normalized} on every axis"),
            current_axis_versions=planned.axis_versions,
            verified_axis_versions=servo,
        )

    state = ModuleState.SKIPPED if planned.state is ModuleState.SKIPPED else ModuleState.VERIFIED
    return ModuleResult(
        item=UpgradeItemType.SERVO,
        state=state,
        current_version=planned.current_version,
        target_version=target,
        # 所有轴都等于目标版本时，单一代表值才是真实的。
        verified_version=target,
        message=(
            "already at the target version; unchanged after the reboot"
            if state is ModuleState.SKIPPED
            else None
        ),
        current_axis_versions=planned.axis_versions,
        verified_axis_versions=servo,
    )


def _format_axes(servo: tuple[AxisVersion, ...]) -> str:
    if not servo:
        return "<none>"
    return ", ".join(f"axis {axis.axis}={axis.version.raw}" for axis in servo)


__all__ = ["VerificationService"]
