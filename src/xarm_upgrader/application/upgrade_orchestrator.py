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

from dataclasses import replace

from xarm_upgrader.application.device_upgrade_runner import DeviceUpgradeRunner
from xarm_upgrader.application.failure_policy import FailurePhase, is_cancellation
from xarm_upgrader.application.models import BatchRequest, DeviceUpgradeRun, ModuleRun
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.application.progress import (
    DEFAULT_PROGRESS_REPORTER,
    ProgressEvent,
    ProgressLogger,
    ProgressReporter,
)
from xarm_upgrader.application.reboot_service import RebootService
from xarm_upgrader.application.result_service import ResultService, utcnow
from xarm_upgrader.application.verification_service import VerificationService
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import (
    ConnectionError as DeviceConnectionError,
)
from xarm_upgrader.domain.exceptions import (
    UpgradeAbort,
    UpgradeCancelled,
    VerificationError,
)
from xarm_upgrader.domain.models.results import DeviceUpgradeResult, ModuleResult
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.ports import DeviceSession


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
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._preflight = preflight
        self._runner = runner
        self._reboot = reboot
        self._verification = verification
        self._results = results
        self._reporter = reporter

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
        device_log = self._reporter.for_device(ip)

        try:
            device_log.emit(
                ProgressEvent(
                    name="stage.start",
                    stage="preflight",
                    detail="connecting and reading identity/versions",
                )
            )
            plan = self._preflight.build_plan(session, request)
        except UpgradeAbort as exc:
            _log_abort(device_log, "preflight", exc)
            modules = self._results.unplanned_modules(
                request.config,
                message=(
                    "not planned: preflight cancelled"
                    if is_cancellation(exc)
                    else "not planned: preflight failed"
                ),
            )
            return self._results.failure_device(
                ip,
                exc,
                phase=FailurePhase.PREFLIGHT,
                modules=modules,
                started_at=started,
            )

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
            device_log.emit(
                ProgressEvent(
                    name="stage.cancelled",
                    level="warning",
                    stage="lock",
                    detail="cancellation requested before the device lock; no write performed",
                )
            )
            return self._results.failure_device(
                ip,
                exc,
                phase=FailurePhase.LOCK,
                modules=_not_started_modules(plan),
                started_at=started,
            )

        try:
            device_log.emit(ProgressEvent(name="lock.acquiring", stage="lock"))
            session.acquire_upgrade_lock()
        except UpgradeAbort as exc:
            _log_abort(device_log, "lock", exc)
            return self._results.failure_device(
                ip,
                exc,
                phase=FailurePhase.LOCK,
                modules=_not_started_modules(plan),
                started_at=started,
            )
        device_log.emit(ProgressEvent(name="lock.acquired", stage="lock"))

        try:
            run = self._runner.run(session, request, plan, cancellation=cancellation)
        except UpgradeAbort as exc:
            _log_abort(device_log, "modules", exc)
            return self._results.failure_device(
                ip,
                exc,
                phase=FailurePhase.MODULES,
                modules=_not_started_modules(plan),
                started_at=started,
            )

        modules = _run_modules(plan, run)
        if run.failure is not None:
            _log_abort(device_log, "modules", run.failure)
            return self._results.failure_device(
                ip,
                run.failure,
                phase=FailurePhase.MODULES,
                modules=modules,
                started_at=started,
            )

        try:
            device_log.emit(
                ProgressEvent(
                    name="reboot.sending",
                    stage="reboot",
                    fields=(("timeout_s", str(request.config.common.reboot_wait_s)),),
                )
            )
            outcome = self._reboot.reboot_once_and_wait(
                session,
                timeout_s=request.config.common.reboot_wait_s,
                cancellation=cancellation,
            )
        except UpgradeAbort as exc:
            _log_abort(device_log, "reboot", exc)
            return self._results.failure_device(
                ip,
                exc,
                phase=FailurePhase.REBOOT,
                modules=modules,
                started_at=started,
            )
        if not outcome.succeeded:
            # 阶段失败用 WARNING；默认级别下唯一的 ERROR 由批次层按最终
            # 设备结果输出，避免同一次失败在控制台出现多条 ERROR。
            device_log.emit(
                ProgressEvent(
                    name="reboot.failed",
                    level="warning",
                    stage="reboot",
                    duration_s=outcome.waited_s,
                    detail=outcome.reason,
                )
            )
            return self._results.failure_device(
                ip,
                DeviceConnectionError(
                    outcome.reason or "the controller did not become reachable after reboot",
                    stage="reboot",
                ),
                phase=FailurePhase.REBOOT,
                modules=modules,
                started_at=started,
            )
        device_log.emit(
            ProgressEvent(
                name="reboot.ready",
                stage="reboot",
                duration_s=outcome.waited_s,
            )
        )

        try:
            device_log.emit(
                ProgressEvent(
                    name="stage.start",
                    stage="verification",
                    detail="re-reading all module versions",
                )
            )
            # 具体会话可提供 CO0 临时输出控制：重启后未使能时，置高 CO0 即可
            # 读取 servo/end_io，无需使能电机。协议要求返回 None 表示不支持。
            output_control = session.verification_output
            verified = self._verification.verify(
                session,
                plan,
                output_control=output_control,
            )
        except UpgradeAbort as exc:
            # 复检失败（或复检期间取消）时仍要保留已执行的模块结果；否则
            # 报告里只剩一个设备级错误，无法判断烧写是否已经完成
            # （2026-12-04 H18 实际踩坑）。
            _log_abort(device_log, "verification", exc)
            return self._results.failure_device(
                ip,
                exc,
                phase=FailurePhase.VERIFICATION,
                modules=modules,
                started_at=started,
            )

        # 复检会重建 ModuleResult；把安装阶段保留下来的设备输出并回去，
        # 否则成功设备的 output_tail 会在最终报告里丢失。
        verified = _with_output_tails(verified, modules)
        mismatched = [module for module in verified if module.state is ModuleState.FAILED]
        if mismatched:
            device_log.emit(
                ProgressEvent(
                    name="verification.failed",
                    level="warning",
                    stage="verification",
                    detail=", ".join(module.item.value for module in mismatched),
                    fields=(("mismatched", str(len(mismatched))),),
                )
            )
            return self._results.failure_device(
                ip,
                VerificationError(_verification_message(mismatched), stage="verification"),
                phase=FailurePhase.VERIFICATION,
                modules=verified,
                started_at=started,
            )
        device_log.emit(ProgressEvent(name="verification.ok", stage="verification"))

        warnings = self._cleanup(session, request, plan, run, cancellation)
        for warning in warnings:
            device_log.emit(
                ProgressEvent(
                    name="cleanup.warning",
                    level="warning",
                    stage="cleanup",
                    detail=warning,
                )
            )
        if not warnings:
            device_log.emit(ProgressEvent(name="cleanup.done", stage="cleanup"))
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
        except UpgradeAbort as exc:
            warnings.append(f"post-verification cleanup did not complete: {exc}")
            return warnings
        for step in steps:
            if not step.succeeded:
                warnings.append(
                    f"post-verification cleanup step {step.name!r} failed: "
                    f"{step.message or 'no detail'}"
                )
        return warnings


def _log_abort(device_log: ProgressLogger, stage: str, error: UpgradeAbort) -> None:
    """阶段中止统一记 WARNING；设备状态由 ``ResultService`` 决定。

    默认级别下只保留一条 ERROR：批次层按最终设备结果输出。阶段日志保留
    错误码与原因，用于定位发生在哪一步；它不再单独升级为 ERROR。
    """
    if is_cancellation(error):
        device_log.emit(
            ProgressEvent(
                name="stage.cancelled",
                level="warning",
                stage=stage,
                detail=str(error),
            )
        )
    else:
        device_log.emit(
            ProgressEvent(
                name="stage.failed",
                level="warning",
                stage=stage,
                error_code=error.code.value,
                detail=str(error),
            )
        )


def _not_started_modules(plan: UpgradePlan) -> tuple[ModuleResult, ...]:
    """计划已生成、但该阶段尚未执行时的模块明细。

    计划里本来就要跳过的模块保持 ``SKIPPED``；需要安装但还没有开始的模块
    记为 ``PENDING``，不能伪装成 ``SKIPPED`` 或 ``FAILED``。
    """
    return tuple(
        ModuleResult(
            item=planned.item,
            state=(
                ModuleState.SKIPPED if planned.state is ModuleState.SKIPPED else ModuleState.PENDING
            ),
            current_version=planned.current_version,
            target_version=planned.target_version,
            message=(
                None
                if planned.state is ModuleState.SKIPPED
                else "not executed: the run stopped before this module started"
            ),
        )
        for planned in plan.items
    )


def _log_plan(device_log: ProgressLogger, plan: UpgradePlan) -> None:
    """一行输出计划摘要，便于控制台直接看到哪些模块会写设备。"""
    parts: list[str] = []
    for item in plan.items:
        current = "-" if item.current_version is None else item.current_version.normalized
        target = item.target_version.normalized
        if item.state is ModuleState.SKIPPED:
            parts.append(f"{item.item.value}={current}(skip)")
        else:
            parts.append(f"{item.item.value}:{current}->{target}")
    device_log.emit(
        ProgressEvent(
            name="plan",
            stage="plan",
            detail="; ".join(parts),
            fields=(("requires_reboot", str(plan.requires_reboot)),),
        )
    )
    for warning in plan.warnings:
        device_log.emit(
            ProgressEvent(
                name="plan.warning",
                level="warning",
                stage="plan",
                detail=warning,
            )
        )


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
        output_tail=report.output_tail if report is not None else (),
    )


def _with_output_tails(
    verified: tuple[ModuleResult, ...],
    installed: tuple[ModuleResult, ...],
) -> tuple[ModuleResult, ...]:
    """把安装阶段记录的设备输出并入复检结果。"""
    tails = {module.item: module.output_tail for module in installed if module.output_tail}
    if not tails:
        return verified
    return tuple(
        replace(module, output_tail=tails[module.item]) if module.item in tails else module
        for module in verified
    )


def _verification_message(mismatched: list[ModuleResult]) -> str:
    return "; ".join(
        f"{module.item.value}: {module.message or 'verification failed'}" for module in mismatched
    )


__all__ = ["UpgradeOrchestrator"]
