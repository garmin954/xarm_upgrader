"""Serialize module execution for one device.

Phase 5 第一项：把六个升级器按固定顺序串起来。本层只做三件事：

1. 按 ``UpgradePlan.items`` 的顺序逐模块执行——顺序由计划层规范化，
   这里不再排序，也不读取配置的 ``items``；
2. 把每个 ``InstallReport`` 转成 ``ModuleRun``；
3. 任一模块失败立即停止，**不重启控制器、不恢复驱动、不重试**。

本层不获取设备锁、不重启、不读取版本。那些属于编排层，因为它们的时机
是跨模块的（锁要在全部模块之前获取，重启要在全部模块成功之后）。
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path

from xarm_upgrader.application.models import (
    BatchRequest,
    DeviceUpgradeRun,
    ModuleRun,
)
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import (
    ModuleInstallError,
    StateTransitionError,
    UpgradeCancelled,
    UpgradeError,
)
from xarm_upgrader.domain.models.upgrade import (
    InstallReport,
    InstallStep,
    UpgradeContext,
    UpgradeItem,
    UpgradePlan,
)
from xarm_upgrader.domain.policies.ordering import UPGRADE_ORDER
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.infrastructure.logging import DeviceLoggerAdapter, progress_logger
from xarm_upgrader.upgrades.base import BaseUpgrader


class DeviceUpgradeRunner:
    """Runs enabled modules in the fixed order, one at a time."""

    def __init__(self, upgraders: Iterable[BaseUpgrader]) -> None:
        by_item: dict[UpgradeItemType, BaseUpgrader] = {}
        for upgrader in upgraders:
            if upgrader.item in by_item:
                raise ValueError(f"duplicate upgrader for {upgrader.item.value}")
            by_item[upgrader.item] = upgrader
        missing = [item.value for item in UPGRADE_ORDER if item not in by_item]
        if missing:
            raise ValueError(f"missing upgraders: {', '.join(missing)}")
        self._upgraders = tuple(by_item[item] for item in UPGRADE_ORDER)

    def run(
        self,
        session: DeviceSession,
        request: BatchRequest,
        plan: UpgradePlan,
        *,
        cancellation: CancellationCheck,
    ) -> DeviceUpgradeRun:
        """按计划顺序执行模块；返回已完成的部分与失败原因。

        失败**不抛出**（``UpgradeCancelled`` 除外地转换成 ``failure``）：
        调用方需要知道失败发生在哪个模块，而异常里没有这个信息。调用方
        据 ``failure`` 决定设备状态，并保证不重启控制器。

        取消只在**模块边界**检查。``flash.py`` 在远端运行，客户端中断
        不会停止它；在烧写途中抛异常只会让本地状态与设备状态脱节
        （``UPGRADE_FLOW.md §4``）。
        """
        modules: list[ModuleRun] = []
        ip = getattr(session, "ip", "-")
        total = len(plan.items)

        for position, planned in enumerate(plan.items, start=1):
            module_log = progress_logger(str(ip), planned.item.value)
            if planned.state is ModuleState.SKIPPED:
                current = (
                    "-" if planned.current_version is None else planned.current_version.normalized
                )
                module_log.info("module %d/%d: skipped, already at %s", position, total, current)
                modules.append(ModuleRun(item=planned.item, state=ModuleState.SKIPPED))
                continue
            if planned.state is not ModuleState.READY:
                raise StateTransitionError(
                    f"plan item {planned.item.value} is in state {planned.state.value}; "
                    "only READY or SKIPPED items may be executed",
                    stage=planned.item.value,
                )

            try:
                cancellation.raise_if_cancelled(planned.item.value)
            except UpgradeCancelled as exc:
                # 取消不是设备失败：保留已完成的模块，由调用方记为 STOPPED。
                module_log.warning(
                    "module %d/%d: cancelled before it started; no write performed",
                    position,
                    total,
                )
                modules.append(ModuleRun(item=planned.item, state=ModuleState.STOPPED))
                return DeviceUpgradeRun(modules=tuple(modules), failure=exc)

            current = "-" if planned.current_version is None else planned.current_version.normalized
            module_log.info(
                "module %d/%d: installing %s -> %s",
                position,
                total,
                current,
                planned.target_version.normalized,
            )
            module_started = time.monotonic()
            module = self._install_one(session, request, plan, planned, cancellation)
            elapsed = time.monotonic() - module_started
            _log_module_result(module_log, planned, module, elapsed, position, total)
            modules.append(module)
            if module.state is ModuleState.STOPPED:
                return DeviceUpgradeRun(
                    modules=tuple(modules),
                    failure=UpgradeCancelled(
                        "upgrade cancelled during module installation",
                        stage=planned.item.value,
                    ),
                )
            if module.state is not ModuleState.INSTALLED:
                return DeviceUpgradeRun(
                    modules=tuple(modules),
                    failure=_failure_for(planned, module),
                )

        return DeviceUpgradeRun(modules=tuple(modules))

    def _install_one(
        self,
        session: DeviceSession,
        request: BatchRequest,
        plan: UpgradePlan,
        planned: UpgradeItem,
        cancellation: CancellationCheck,
    ) -> ModuleRun:
        package = planned.package
        if package is None:
            # 计划层保证 READY 必有包；这里再挡一次，避免把 None 传下去。
            raise StateTransitionError(
                f"plan item {planned.item.value} is READY but has no package",
                stage=planned.item.value,
            )
        context = self.context_for(request, plan, planned, cancellation)
        upgrader = self._upgrader_for(planned.item)

        try:
            report = upgrader.install(session, context, package)
        except UpgradeCancelled:
            # 取消不是设备失败。安装器若在安全边界内检查取消，模块记为
            # STOPPED 而不是 FAILED，否则批次汇总会把它算成设备故障。
            return ModuleRun(item=planned.item, state=ModuleState.STOPPED)
        except UpgradeError as exc:
            return ModuleRun(
                item=planned.item,
                state=ModuleState.FAILED,
                report=_synthetic_report(planned, exc),
            )
        if report.failure_step is not None or report.error_code is not None:
            return ModuleRun(item=planned.item, state=ModuleState.FAILED, report=report)
        return ModuleRun(item=planned.item, state=ModuleState.INSTALLED, report=report)

    def context_for(
        self,
        request: BatchRequest,
        plan: UpgradePlan,
        planned: UpgradeItem,
        cancellation: CancellationCheck,
    ) -> UpgradeContext:
        """构造一次模块安装的上下文。

        ``versions`` 来自计划快照；``flash_retry`` 来自配置（加载器已强制为 0）。
        安装器与清理钩子共用同一个构造函数，避免两处出现不同的超时值。
        """
        return UpgradeContext(
            device=plan.device,
            # 版本快照来自计划阶段，安装阶段不重新读设备。
            versions=plan.versions,
            target_version=planned.target_version,
            package_root=request.config.paths.package_root,
            flash_tool_dir=request.config.paths.flash_tool_dir,
            command_timeout_s=request.config.common.command_timeout_s,
            transfer_timeout_s=request.config.common.command_timeout_s,
            flash_retry=request.config.common.flash_retry,
            cancellation=cancellation,
        )

    def cleanup_after_verification(
        self,
        session: DeviceSession,
        request: BatchRequest,
        plan: UpgradePlan,
        run: DeviceUpgradeRun,
        *,
        cancellation: CancellationCheck,
    ) -> tuple[InstallStep, ...]:
        """对**本次实际安装成功**的模块执行复检后清理。

        跳过与失败的模块不调用：跳过没有产生清理对象，失败时回滚点必须保留。
        """
        steps: list[InstallStep] = []
        installed = {module.item for module in run.modules if module.state is ModuleState.INSTALLED}
        for planned in plan.items:
            if planned.item not in installed:
                continue
            context = self.context_for(request, plan, planned, cancellation)
            steps.extend(
                self._upgrader_for(planned.item).cleanup_after_verification(session, context)
            )
        return tuple(steps)

    def _upgrader_for(self, item: UpgradeItemType) -> BaseUpgrader:
        for upgrader in self._upgraders:
            if upgrader.item is item:
                return upgrader
        raise ValueError(f"no upgrader registered for {item.value}")


def _log_module_result(
    module_log: DeviceLoggerAdapter,
    planned: UpgradeItem,
    module: ModuleRun,
    elapsed_s: float,
    position: int,
    total: int,
) -> None:
    """输出单模块结果；失败时带错误码和安装器给出的原因。"""
    if module.state is ModuleState.INSTALLED:
        module_log.info("module %d/%d: installed in %.1fs", position, total, elapsed_s)
        return
    if module.state is ModuleState.STOPPED:
        module_log.warning(
            "module %d/%d: stopped after cancellation (%.1fs)",
            position,
            total,
            elapsed_s,
        )
        return
    report = module.report
    code = ""
    if report is not None and report.error_code is not None:
        code = f" [{report.error_code.value}]"
    reason = ""
    if report is not None and report.reason:
        reason = f": {report.reason}"
    module_log.error(
        "module %d/%d: failed in %.1fs%s (target %s)%s",
        position,
        total,
        elapsed_s,
        code,
        planned.target_version.normalized,
        reason,
    )


def _failure_for(planned: UpgradeItem, module: ModuleRun) -> UpgradeError:
    """把失败模块转换成可记录的异常对象。"""
    report = module.report
    if report is not None and report.error_code is not None:
        return ModuleInstallError(
            report.reason or f"{planned.item.value} installation failed",
            item=planned.item,
            error_code=report.error_code,
            stage=report.failure_step,
        )
    return ModuleInstallError(
        f"{planned.item.value} installation failed without a typed error code",
        item=planned.item,
        error_code=None,
        stage=planned.item.value,
    )


def _synthetic_report(planned: UpgradeItem, error: UpgradeError) -> InstallReport:
    """安装器直接抛异常（而不是返回失败报告）时，补一份最小报告。

    没有它，结果里就只剩一个错误码，看不出失败发生在哪个模块的哪一步。
    """
    now = datetime.now(timezone.utc)
    package_path = Path(planned.package.path) if planned.package else Path()
    return InstallReport(
        item=planned.item,
        started_at=now,
        finished_at=now,
        package_path=package_path,
        package_sha256=planned.package.sha256 if planned.package else None,
        version_before=planned.current_version,
        failure_step=error.stage or planned.item.value,
        error_code=error.code,
        reason=str(error),
    )


__all__ = ["DeviceUpgradeRunner"]
