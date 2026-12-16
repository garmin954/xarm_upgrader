"""按计划顺序串行执行单台设备的模块。

逐项执行 ``UpgradePlan.items``，把每个 ``InstallReport`` 转成 ``ModuleRun``；
任一模块失败立即停止，不重启控制器、不恢复驱动、不在模块层重跑失败模块
（驱动烧写内部按 ``common.retry`` 重新执行 ``flash.py`` 除外）。不获取
设备锁、不重启、不读版本——这些跨模块时机属于编排层。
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
from xarm_upgrader.application.report_projection import install_report_lines
from xarm_upgrader.config.constants import COMMAND_TIMEOUT_S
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
from xarm_upgrader.progress import (
    DEFAULT_PROGRESS_REPORTER,
    ProgressEvent,
    ProgressLogger,
    ProgressReporter,
)
from xarm_upgrader.upgrades.base import BaseUpgrader


class DeviceUpgradeRunner:
    """按固定顺序逐个执行已启用的模块。"""

    def __init__(
        self,
        upgraders: Iterable[BaseUpgrader],
        *,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        by_item: dict[UpgradeItemType, BaseUpgrader] = {}
        for upgrader in upgraders:
            if upgrader.item in by_item:
                raise ValueError(f"duplicate upgrader for {upgrader.item.value}")
            by_item[upgrader.item] = upgrader
        missing = [item.value for item in UPGRADE_ORDER if item not in by_item]
        if missing:
            raise ValueError(f"missing upgraders: {', '.join(missing)}")
        self._upgraders = tuple(by_item[item] for item in UPGRADE_ORDER)
        self._reporter = reporter

    def run(
        self,
        session: DeviceSession,
        request: BatchRequest,
        plan: UpgradePlan,
        *,
        cancellation: CancellationCheck,
    ) -> DeviceUpgradeRun:
        """按计划顺序执行模块；返回已完成的部分与失败原因。

        失败不抛出（``UpgradeCancelled`` 转成 ``failure``），调用方据此决定
        设备状态并保证不重启控制器。取消只在模块边界检查：``flash.py`` 在
        远端运行，烧写途中中断本地不会停止它，因此不在烧写过程中打断。
        """
        modules: list[ModuleRun] = []
        ip = getattr(session, "ip", "-")
        total = len(plan.items)

        for position, planned in enumerate(plan.items, start=1):
            module_log = self._reporter.for_device(str(ip), planned.item.value)
            if planned.state is ModuleState.SKIPPED:
                current = (
                    "-" if planned.current_version is None else planned.current_version.normalized
                )
                module_log.emit(
                    ProgressEvent(
                        name="module.skipped",
                        item=planned.item.value,
                        index=position,
                        total=total,
                        current_version=current,
                    )
                )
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
                module_log.emit(
                    ProgressEvent(
                        name="module.cancelled",
                        level="warning",
                        item=planned.item.value,
                        index=position,
                        total=total,
                    )
                )
                modules.append(ModuleRun(item=planned.item, state=ModuleState.STOPPED))
                return DeviceUpgradeRun(modules=tuple(modules), failure=exc)

            current = "-" if planned.current_version is None else planned.current_version.normalized
            module_log.emit(
                ProgressEvent(
                    name="module.start",
                    item=planned.item.value,
                    index=position,
                    total=total,
                    current_version=current,
                    target_version=planned.target_version.normalized,
                )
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
        """安装一个计划项，并把安装器结果映射成 ``ModuleRun``。

        ``planned`` 必须已判定为 ``READY`` 且有唯一包。安装器抛
        ``UpgradeCancelled`` 记为 ``STOPPED``；抛其他 ``UpgradeError`` 记为
        ``FAILED`` 并补一份最小报告；正常返回但报告带 ``failure_step`` 或
        ``error_code`` 也记为 ``FAILED``，否则 ``INSTALLED``。本方法不抛安装
        失败，由 ``run()`` 汇总成 ``DeviceUpgradeRun.failure``。
        """
        # 计划层保证 READY 项一定有唯一包；这里再挡一次，避免把 None 传给
        # 安装器后才在更深层报出难以定位的 AttributeError。
        package = planned.package
        if package is None:
            raise StateTransitionError(
                f"plan item {planned.item.value} is READY but has no package",
                stage=planned.item.value,
            )

        # 上下文里的版本、设备身份、超时和取消令牌全部来自计划快照/配置。
        # 安装阶段不重新读设备，避免“计划时是一个状态、安装时又变成另一个”
        # 的竞态；设备锁和重启由编排层在更外层负责。
        context = self.context_for(request, plan, planned, cancellation)
        # 六类模块各有独立升级器；这里按计划项取实现，不在本层写 if/else。
        upgrader = self._upgrader_for(planned.item)

        try:
            # 安装器是唯一接触设备写操作的层：上传、执行脚本、烧写、校验都在
            # 它的内部完成。本层只接收它返回的 InstallReport 或领域异常。
            report = upgrader.install(session, context, package)
        except UpgradeCancelled:
            # 取消不是设备失败。安装器只在定义好的安全边界检查取消；此时
            # 模块记为 STOPPED，批次汇总不会把它算成设备故障，后续模块也
            # 不会再启动。
            return ModuleRun(item=planned.item, state=ModuleState.STOPPED)
        except UpgradeError as exc:
            # 安装器可能直接抛领域异常（例如上传失败、命令超时、包校验失败），
            # 而不是返回失败报告。补一份最小报告，保留 item/错误码/stage，
            # 否则最终结果里只剩一个错误码，看不出失败发生在哪个模块哪一步。
            return ModuleRun(
                item=planned.item,
                state=ModuleState.FAILED,
                report=_synthetic_report(planned, exc),
            )

        # 安装器也可能“正常返回但报告失败”：例如脚本退出码非 0、关键文件
        # 大小不符、回滚失败。不能只看有没有抛异常，必须同时检查报告里的
        # failure_step / error_code。
        if report.failure_step is not None or report.error_code is not None:
            return ModuleRun(item=planned.item, state=ModuleState.FAILED, report=report)
        # 报告无失败标记才视为安装成功；是否真正生效仍要等重启后的复检。
        return ModuleRun(item=planned.item, state=ModuleState.INSTALLED, report=report)

    def context_for(
        self,
        request: BatchRequest,
        plan: UpgradePlan,
        planned: UpgradeItem,
        cancellation: CancellationCheck,
    ) -> UpgradeContext:
        """构造一次模块安装的上下文。

        ``versions`` 来自计划快照；命令超时使用固定常量，驱动烧写重试次数
        取配置 ``common.retry``。安装器与清理钩子共用同一个构造函数，避免
        两处出现不同的超时或重试值。
        """
        return UpgradeContext(
            device=plan.device,
            # 版本快照来自计划阶段，安装阶段不重新读设备。
            versions=plan.versions,
            target_version=planned.target_version,
            package_root=request.config.paths.package_root,
            flash_tool_dir=request.config.paths.flash_tool_dir,
            command_timeout_s=COMMAND_TIMEOUT_S,
            transfer_timeout_s=COMMAND_TIMEOUT_S,
            driver_retry=request.config.common.retry,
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
    module_log: ProgressLogger,
    planned: UpgradeItem,
    module: ModuleRun,
    elapsed_s: float,
    position: int,
    total: int,
) -> None:
    """输出单模块结果；失败时带错误码、目标版本和耗时。"""
    if module.state is ModuleState.INSTALLED:
        module_log.emit(
            ProgressEvent(
                name="module.installed",
                item=planned.item.value,
                index=position,
                total=total,
                duration_s=elapsed_s,
            )
        )
        _log_report_details(module_log, module.report)
        _log_output_tail(module_log, module.report)
        return
    if module.state is ModuleState.STOPPED:
        module_log.emit(
            ProgressEvent(
                name="module.stopped",
                level="warning",
                item=planned.item.value,
                index=position,
                total=total,
                duration_s=elapsed_s,
            )
        )
        return
    report = module.report
    # 失败原因由设备级最终结果统一输出；这里只保留模块序号、错误码、
    # target 和耗时，避免同一段 reason 在模块层和设备层各打印一次。
    module_log.emit(
        ProgressEvent(
            name="module.failed",
            level="warning",
            item=planned.item.value,
            index=position,
            total=total,
            duration_s=elapsed_s,
            error_code=(
                None if report is None or report.error_code is None else report.error_code.value
            ),
            target_version=planned.target_version.normalized,
        )
    )
    _log_report_details(module_log, report)
    _log_output_tail(module_log, report)


def _log_report_details(module_log: ProgressLogger, report: InstallReport | None) -> None:
    """记录安装报告中的步骤、失败步骤与 warnings。"""
    if report is None:
        return
    for line in install_report_lines(report):
        module_log.info("%s", line)


def _log_output_tail(module_log: ProgressLogger, report: InstallReport | None) -> None:
    """把设备端脚本输出尾部写入日志；不进入成功判定。"""
    if report is None or not report.output_tail:
        return
    module_log.info("device output (last %d non-empty line(s)):", len(report.output_tail))
    for line in report.output_tail:
        module_log.info("  | %s", line)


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
