"""Per-device orchestration: preflight, lock, modules, one reboot, verify.

流程与状态（``docs/UPGRADE_FLOW.md §2``）：

```text
PENDING -> PREFLIGHT -> READY -> UPGRADING -> REBOOTING -> VERIFYING -> SUCCESS
```

异常分支：

* 身份/版本/架构/包校验失败 → ``BLOCKED``（设备本身没有问题，只是不满足
  升级条件）；
* 连接失败 → ``FAILED``；
* 任一模块失败 → ``FAILED``，**不重启**；
* 取消 → ``STOPPED``，**不重启**；
* 全部跳过 → ``NO_UPGRADE_REQUIRED``，不获取锁、不重启、不复检。

安全约束：

* 设备锁只在计划构建成功、**准备写设备之前**获取（读取阶段不占用）。
* 整机重启最多一次，且只在全部启用模块安装成功后。
* 失败路径不恢复驱动、不启动服务、不重启控制器（AGENTS.md 规则 7）。
* 复检必须使用重启后重新建立的会话；``session`` 在 ``reboot()`` 后由
  ``wait_until_ready()`` 重连。
"""

from __future__ import annotations

from xarm_upgrader.application.device_upgrade_runner import DeviceUpgradeRunner
from xarm_upgrader.application.models import BatchRequest, DeviceUpgradeRun, ModuleRun
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.application.reboot_service import RebootService
from xarm_upgrader.application.result_service import ResultService, utcnow
from xarm_upgrader.application.verification_service import VerificationService
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import (
    ConnectionError as DeviceConnectionError,
)
from xarm_upgrader.domain.exceptions import (
    DeviceBusyError,
    UpgradeCancelled,
    UpgradeError,
    VerificationError,
)
from xarm_upgrader.domain.models.results import DeviceUpgradeResult, ModuleResult
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.infrastructure.logging import DeviceLoggerAdapter, progress_logger


class UpgradeOrchestrator:
    """Coordinates one device through preflight, modules, reboot, and verify."""

    def __init__(
        self,
        *,
        preflight: PreflightService,
        runner: DeviceUpgradeRunner,
        reboot: RebootService,
        verification: VerificationService,
        results: ResultService,
    ) -> None:
        self._preflight = preflight
        self._runner = runner
        self._reboot = reboot
        self._verification = verification
        self._results = results

    def upgrade_device(
        self,
        session: DeviceSession,
        request: BatchRequest,
        *,
        cancellation: CancellationCheck,
    ) -> DeviceUpgradeResult:
        """执行一台设备的完整流程；所有预期错误都转成结果，不向外抛。"""
        started = utcnow()
        ip = session.ip
        device_log = progress_logger(ip)

        try:
            device_log.info("preflight: connecting and reading identity/versions")
            plan = self._preflight.build_plan(session, request)
        except UpgradeCancelled as exc:
            device_log.warning("preflight cancelled: %s", exc)
            modules = self._results.unplanned_modules(
                request.config,
                message="not planned: preflight cancelled",
            )
            return self._results.stopped_device(ip, exc, modules=modules, started_at=started)
        except UpgradeError as exc:
            device_log.error("preflight blocked [%s]: %s", exc.code.value, exc)
            modules = self._results.unplanned_modules(
                request.config,
                message="not planned: preflight failed",
            )
            return self._results.device_for_error(ip, exc, modules=modules, started_at=started)

        _log_plan(device_log, plan)
        if not plan.requires_reboot:
            # 全部模块都在目标版本上：不获取锁、不重启、不复检。
            device_log.info("nothing to upgrade; no lock, no reboot, no verification")
            return self._results.no_upgrade_device(ip, _planned_modules(plan), started_at=started)

        try:
            # 获取设备锁是进入写阶段的第一个动作；取消若发生在预检期间，
            # 必须在这里停下，不能先写锁文件再等模块边界。
            cancellation.raise_if_cancelled("lock")
        except UpgradeCancelled as exc:
            device_log.warning("cancellation requested before the device lock; no write performed")
            return self._results.stopped_device(ip, exc, started_at=started)

        try:
            device_log.info("lock: acquiring the device upgrade lock")
            session.acquire_upgrade_lock()
        except DeviceBusyError as exc:
            device_log.error("lock: device is busy: %s", exc)
            return self._results.blocked_device(ip, exc, started_at=started)
        except UpgradeError as exc:
            device_log.error("lock: acquisition failed: %s", exc)
            return self._results.failed_device(ip, exc, started_at=started)
        device_log.info("lock: acquired")

        try:
            run = self._runner.run(session, request, plan, cancellation=cancellation)
        except UpgradeCancelled as exc:
            device_log.warning("modules cancelled: %s", exc)
            return self._results.stopped_device(ip, exc, started_at=started)
        except UpgradeError as exc:
            device_log.error("module execution failed: %s", exc)
            return self._results.failed_device(ip, exc, started_at=started)

        modules = _run_modules(plan, run)
        if run.failure is not None:
            if isinstance(run.failure, UpgradeCancelled):
                device_log.warning("modules cancelled; the controller will not be rebooted")
                return self._results.stopped_device(
                    ip, run.failure, modules=modules, started_at=started
                )
            return self._results.failed_device(ip, run.failure, modules=modules, started_at=started)

        try:
            device_log.info(
                "reboot: all modules installed; sending the single controller reboot "
                "(wait up to %ss)",
                request.config.common.reboot_wait_s,
            )
            outcome = self._reboot.reboot_once_and_wait(
                session,
                timeout_s=request.config.common.reboot_wait_s,
                cancellation=cancellation,
            )
        except UpgradeCancelled as exc:
            device_log.warning("cancellation requested before the reboot; no reboot performed")
            return self._results.stopped_device(ip, exc, modules=modules, started_at=started)
        except UpgradeError as exc:
            device_log.error("reboot failed: %s", exc)
            return self._results.failed_device(ip, exc, modules=modules, started_at=started)
        if not outcome.succeeded:
            device_log.error(
                "reboot: the controller did not become ready after %.1fs: %s",
                outcome.waited_s,
                outcome.reason or "no detail",
            )
            return self._results.failed_device(
                ip,
                DeviceConnectionError(
                    outcome.reason or "the controller did not become reachable after reboot",
                    stage="reboot",
                ),
                modules=modules,
                started_at=started,
            )
        device_log.info("reboot: controller ready after %.1fs", outcome.waited_s)

        try:
            device_log.info("verification: re-reading all module versions")
            # 具体会话可提供 CO0 临时输出控制：重启后未使能时，置高 CO0 即可
            # 读取 servo/end_io，无需使能电机。假会话没有该属性时保持原行为。
            output_control = getattr(session, "verification_output", None)
            verified = self._verification.verify(
                session,
                plan,
                output_control=output_control,
            )
        except UpgradeError as exc:
            # 复检失败时仍要保留已执行的模块结果；否则报告里只剩一个设备级
            # 错误，无法判断烧写是否已经完成（2026-12-04 H18 实际踩坑）。
            device_log.error("verification failed: %s", exc)
            return self._results.failed_device(ip, exc, modules=modules, started_at=started)

        mismatched = [module for module in verified if module.state is ModuleState.FAILED]
        if mismatched:
            device_log.error(
                "verification: %d module(s) did not match the target: %s",
                len(mismatched),
                ", ".join(module.item.value for module in mismatched),
            )
            return self._results.failed_device(
                ip,
                VerificationError(_verification_message(mismatched), stage="verification"),
                modules=verified,
                started_at=started,
            )
        device_log.info("verification: every enabled module matches its target version")

        warnings = self._cleanup(session, request, plan, run, cancellation)
        for warning in warnings:
            device_log.warning("cleanup: %s", warning)
        if not warnings:
            device_log.info("cleanup: post-verification cleanup completed")
        return self._results.success_device(
            ip,
            verified,
            started_at=started,
            message="; ".join(warnings) if warnings else None,
        )

    def _cleanup(
        self,
        session: DeviceSession,
        request: BatchRequest,
        plan: UpgradePlan,
        run: DeviceUpgradeRun,
        cancellation: CancellationCheck,
    ) -> list[str]:
        """复检通过后的清理；失败只记警告，不把已通过的设备判为失败。"""
        warnings: list[str] = []
        try:
            steps = self._runner.cleanup_after_verification(
                session, request, plan, run, cancellation=cancellation
            )
        except UpgradeError as exc:
            warnings.append(f"post-verification cleanup failed: {exc}")
            return warnings
        for step in steps:
            if not step.succeeded:
                warnings.append(
                    f"post-verification cleanup step {step.name!r} failed: "
                    f"{step.message or 'no detail'}"
                )
        return warnings


def _log_plan(device_log: DeviceLoggerAdapter, plan: UpgradePlan) -> None:
    """一行输出计划摘要，便于控制台直接看到哪些模块会写设备。"""
    parts: list[str] = []
    for item in plan.items:
        current = "-" if item.current_version is None else item.current_version.normalized
        target = item.target_version.normalized
        if item.state is ModuleState.SKIPPED:
            parts.append(f"{item.item.value}={current}(skip)")
        else:
            parts.append(f"{item.item.value}:{current}->{target}")
    device_log.info(
        "plan: %s; requires_reboot=%s",
        "; ".join(parts),
        plan.requires_reboot,
    )
    for warning in plan.warnings:
        device_log.warning("plan warning: %s", warning)


def _planned_modules(plan: UpgradePlan) -> tuple[ModuleResult, ...]:
    """全部跳过时的模块结果：计划里的每一项都是 ``SKIPPED``。"""
    return tuple(
        ModuleResult(
            item=planned.item,
            state=planned.state,
            current_version=planned.current_version,
            target_version=planned.target_version,
        )
        for planned in plan.items
    )


def _run_modules(
    plan: UpgradePlan,
    run: DeviceUpgradeRun,
) -> tuple[ModuleResult, ...]:
    """把逐模块执行结果转成最终结果。

    失败后未执行的模块在 ``run.modules`` 里不存在；这里补成 ``PENDING``，
    让操作员一眼看出"这台设备还有哪些模块根本没跑"。
    """
    executed = {module.item: module for module in run.modules}
    results: list[ModuleResult] = []
    for planned in plan.items:
        module = executed.get(planned.item)
        if module is None:
            results.append(
                ModuleResult(
                    item=planned.item,
                    state=ModuleState.PENDING,
                    current_version=planned.current_version,
                    target_version=planned.target_version,
                    message="not executed because an earlier module did not succeed",
                )
            )
        else:
            results.append(_module_result(planned, module))
    return tuple(results)


def _module_result(planned: UpgradeItem, module: ModuleRun) -> ModuleResult:
    report = module.report
    failed = module.state is ModuleState.FAILED
    return ModuleResult(
        item=planned.item,
        state=module.state,
        current_version=planned.current_version,
        target_version=planned.target_version,
        error_code=report.error_code if report is not None and failed else None,
        message=(report.reason if report is not None and failed and report.reason else None),
    )


def _verification_message(mismatched: list[ModuleResult]) -> str:
    return "; ".join(
        f"{module.item.value}: {module.message or 'verification failed'}" for module in mismatched
    )


__all__ = ["UpgradeOrchestrator"]
