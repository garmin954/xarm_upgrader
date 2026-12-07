"""Post-reboot version verification.

重启后**必须重新连接**并重新读取六类版本；本服务不接受重启前的任何缓存
值。判定规则来自 ``docs/UPGRADE_FLOW.md §9``：

* 启用且需要升级的模块：复检值必须等于目标版本；
* 正常跳过的模块：复检值必须仍等于目标版本（升级前它就在目标上，
  变化说明有意外改动）；
* 禁用模块：只记录，不作要求；
* 任一启用模块不匹配 → 该模块 ``FAILED``，设备最终状态由编排层记为
  ``FAILED``。
"""

from __future__ import annotations

import time
from collections.abc import Callable

from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import UpgradeError
from xarm_upgrader.domain.models.device import AxisVersion, DeviceVersions
from xarm_upgrader.domain.models.results import ModuleResult
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.policies.ordering import UPGRADE_ORDER
from xarm_upgrader.domain.ports import DeviceSession, VerificationOutputControl
from xarm_upgrader.infrastructure.logging import DeviceLoggerAdapter, progress_logger

#: 置高 CO0 后等待版本可读的时限；真机实测约 1.2s。
CO0_VERIFY_TIMEOUT_S = 30.0
#: CO0 置高后重试读取版本的间隔。
CO0_VERIFY_POLL_S = 0.5


class VerificationService:
    """Re-read every enabled module version after reconnect."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        co0_timeout_s: float = CO0_VERIFY_TIMEOUT_S,
        co0_poll_s: float = CO0_VERIFY_POLL_S,
    ) -> None:
        self._clock = clock
        self._sleep = sleep
        self._co0_timeout_s = co0_timeout_s
        self._co0_poll_s = co0_poll_s

    def verify(
        self,
        session: DeviceSession,
        plan: UpgradePlan,
        *,
        output_control: VerificationOutputControl | None = None,
    ) -> tuple[ModuleResult, ...]:
        """按固定顺序复检六类版本。

        Studio 启用时使用 ``read_strict_versions()``：Studio 读不到时不能
        当作"无需升级"。Studio 禁用时用 ``read_versions()``——一个禁用模块
        读取失败不应让整台设备失败。

        首次读取失败且计划包含 servo/end_io 时，若提供 ``output_control``，
        本服务会临时把 CO0 置高并在限定时间内重试只读版本，结束后恢复 CO0。
        CO0 置高不使能电机、不发送运动命令；这是 2026-12-07 真机确认的
        重启后复检路径。
        """
        versions = self._read_versions_with_co0(session, plan, output_control)
        ip = str(getattr(session, "ip", "-"))
        results: list[ModuleResult] = []
        for item in UPGRADE_ORDER:
            planned = _planned_item(plan, item)
            if item is UpgradeItemType.SERVO:
                result = _verify_servo(planned, versions, axis_count=plan.device.axis_count)
            else:
                result = _verify_single(item, planned, versions)
            _log_verify_result(progress_logger(ip, item.value), result)
            results.append(result)
        return tuple(results)

    def _read_versions_with_co0(
        self,
        session: DeviceSession,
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
            ip = str(getattr(session, "ip", "-"))
            progress_logger(ip, "verification").info(
                "version read failed; setting CO0 high and retrying without "
                "enabling the arm (first error: %s)",
                first_error,
            )
            try:
                output_control.set_high()
                return self._retry_read_versions(session, plan, first_error)
            finally:
                # 只要 set_high 被调用过就恢复；具体实现负责判断是否真的写过。
                output_control.restore()

    def _retry_read_versions(
        self,
        session: DeviceSession,
        plan: UpgradePlan,
        first_error: UpgradeError,
    ) -> DeviceVersions:
        """在 CO0 高电平窗口内按固定间隔重试，直到可读或超时。"""
        started = self._clock()
        last_error = first_error
        while True:
            try:
                return self._read_versions(session, plan)
            except UpgradeError as exc:
                last_error = exc
            if self._clock() - started >= self._co0_timeout_s:
                raise last_error
            self._sleep(self._co0_poll_s)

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
        session: DeviceSession,
        plan: UpgradePlan,
    ) -> DeviceVersions:
        studio_enabled = any(planned.item is UpgradeItemType.STUDIO for planned in plan.items)
        if studio_enabled:
            return session.read_strict_versions()
        return session.read_versions()


def _log_verify_result(module_log: DeviceLoggerAdapter, result: ModuleResult) -> None:
    """输出单个模块的复检结果。"""
    if result.state is ModuleState.FAILED:
        module_log.error("verification failed: %s", result.message or "no detail")
        return
    version = result.verified_version or result.current_version
    text = "-" if version is None else version.normalized
    if result.state is ModuleState.VERIFIED:
        module_log.info("verified %s", text)
    else:
        module_log.info("unchanged %s (skipped)", text)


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
    )


def _format_axes(servo: tuple[AxisVersion, ...]) -> str:
    if not servo:
        return "<none>"
    return ", ".join(f"axis {axis.axis}={axis.version.raw}" for axis in servo)


__all__ = ["VerificationService"]
