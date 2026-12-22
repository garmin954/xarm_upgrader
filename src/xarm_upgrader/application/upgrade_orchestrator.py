"""单台设备编排：预检、加锁、模块、一次重启、复检。

状态流：PENDING → PREFLIGHT → READY → UPGRADING → REBOOTING → VERIFYING
→ SUCCESS。身份/版本/架构/包校验失败记 ``BLOCKED``，连接失败记 ``FAILED``；
模块失败记 ``FAILED``、取消记 ``STOPPED``，两者都不重启；全部跳过记
``NO_UPGRADE_REQUIRED``，不加锁、不重启、不复检。

安全约束：设备锁只在计划构建成功、准备写设备前获取；整机最多重启一次，
且只在全部启用模块成功后；失败路径不恢复驱动、不启动服务、不重启控制器；
复检必须用 ``reboot()`` 后经 ``wait_until_ready()`` 重连的会话。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import NoReturn, TypeVar

from xarm_upgrader.application.device_upgrade_runner import DeviceUpgradeRunner
from xarm_upgrader.application.failure_policy import FailurePhase, is_cancellation
from xarm_upgrader.application.lock_release import lock_release_error, lock_release_warning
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
    UpgradeAbort,
    UpgradeCancelled,
    VerificationError,
)
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.progress import (
    DEFAULT_PROGRESS_REPORTER,
    ProgressEvent,
    ProgressLogger,
    ProgressReporter,
)
from xarm_upgrader.results import DeviceUpgradeResult, ModuleResult

T = TypeVar("T")


@dataclass(slots=True)
class _DeviceRun:
    """一次设备运行的内部状态；只在单个 ``upgrade_device`` 调用内复用。"""

    session: DeviceSession
    request: BatchRequest
    cancellation: CancellationCheck
    ip: str
    started: datetime
    log: ProgressLogger
    plan: UpgradePlan | None = None
    run: DeviceUpgradeRun | None = None
    modules: tuple[ModuleResult, ...] = ()


class _PhaseFailed(Exception):
    """阶段中止已经转成设备结果；只在 lifecycle 内部向上传播一次。"""

    def __init__(self, result: DeviceUpgradeResult) -> None:
        super().__init__(result.message or "device run failed")
        self.result = result


class UpgradeOrchestrator:
    """编排单台设备的预检、模块、重启与复检。"""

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
        state = _DeviceRun(
            session=session,
            request=request,
            cancellation=cancellation,
            ip=session.ip,
            started=utcnow(),
            log=self._reporter.for_device(session.ip),
        )
        try:
            result = self._run(state)
        except _PhaseFailed as failed:
            result = failed.result
        return self._with_lock_release_warning(state, result)

    def _with_lock_release_warning(
        self,
        state: _DeviceRun,
        result: DeviceUpgradeResult,
    ) -> DeviceUpgradeResult:
        """把重启前释放锁失败写入日志和设备结果，避免锁残留被静默忽略。"""
        error = lock_release_error(state.session)
        if error is None:
            return result
        warning = lock_release_warning(error)
        state.log.emit(
            ProgressEvent(
                name="lock.release_failed",
                level="warning",
                stage="lock",
                detail=warning,
            )
        )
        message = warning if result.message is None else f"{result.message}; {warning}"
        return replace(result, message=message)

    def _run(self, state: _DeviceRun) -> DeviceUpgradeResult:
        """按固定阶段顺序运行；阶段内部只做设备操作。"""
        state.log.emit(
            ProgressEvent(
                name="stage.start",
                stage="preflight",
                detail="connecting and reading identity/versions",
            )
        )
        # 预检阶段：连接设备，读架构/身份/版本，完成全部校验后生成升级计划。
        plan = self._phase(
            state,
            "preflight",
            FailurePhase.PREFLIGHT,
            lambda: self._preflight.build_plan(state.session, state.request),
            lambda error: self._results.unplanned_modules(
                state.request.config,
                message=(
                    "not planned: preflight cancelled"
                    if is_cancellation(error)
                    else "not planned: preflight failed"
                ),
            ),
        )
        state.plan = plan
        _log_plan(state.log, plan)
        if not plan.requires_reboot:
            # 全部模块都在目标版本上：不获取锁、不重启、不复检。
            state.log.info("nothing to upgrade; no lock, no reboot, no verification")
            return self._results.no_upgrade_device(
                state.ip,
                _planned_modules(plan),
                started_at=state.started,
                identity=plan.device,
            )

        # 获取设备锁是进入写阶段的第一个动作；取消若发生在预检期间，
        # 必须在这里停下，不能先写锁文件再等模块边界。
        self._cancel_before_lock(state, plan)

        state.log.emit(ProgressEvent(name="lock.acquiring", stage="lock"))
        # 获取设备锁；被占用、残留或跨客户端时抛 DeviceBusyError，设备记为 BLOCKED。
        self._phase(
            state,
            "lock",
            FailurePhase.LOCK,
            lambda: state.session.acquire_upgrade_lock(),
            lambda _error: _not_started_modules(plan),
        )
        state.log.emit(ProgressEvent(name="lock.acquired", stage="lock"))

        # 模块执行：按计划顺序安装；失败经 run.failure 返回，由下方转为设备结果（不重启）。
        run = self._phase(
            state,
            "modules",
            FailurePhase.MODULES,
            lambda: self._runner.run(
                state.session,
                state.request,
                plan,
                cancellation=state.cancellation,
            ),
            lambda _error: _not_started_modules(plan),
        )
        state.run = run
        state.modules = _run_modules(plan, run)
        if run.failure is not None:
            self._fail(state, "modules", run.failure, FailurePhase.MODULES, state.modules)

        if state.request.skip_controller_reboot:
            # 诊断入口可显式跳过整机重启；仍保留取消边界并继续最终复检。
            state.log.emit(
                ProgressEvent(
                    name="reboot.skipped",
                    stage="reboot",
                    detail=(
                        "controller reboot skipped by request; "
                        "verifying versions on the existing session"
                    ),
                )
            )
            self._phase(
                state,
                "reboot",
                FailurePhase.REBOOT,
                lambda: state.cancellation.raise_if_cancelled("reboot"),
                lambda _error: state.modules,
            )
        else:
            state.log.emit(
                ProgressEvent(
                    name="reboot.sending",
                    stage="reboot",
                    fields=(("timeout_s", str(state.request.config.common.reboot_wait_s)),),
                )
            )
            # 唯一一次整机重启：全部模块成功后下发，并在 reboot_wait_s 内等待恢复。
            outcome = self._phase(
                state,
                "reboot",
                FailurePhase.REBOOT,
                lambda: self._reboot.reboot_once_and_wait(
                    state.session,
                    timeout_s=state.request.config.common.reboot_wait_s,
                    cancellation=state.cancellation,
                ),
                lambda _error: state.modules,
            )
            if not outcome.succeeded:
                # 阶段失败用 WARNING；默认级别下唯一的 ERROR 由批次层按最终
                # 设备结果输出，避免同一次失败在控制台出现多条 ERROR。
                state.log.emit(
                    ProgressEvent(
                        name="reboot.failed",
                        level="warning",
                        stage="reboot",
                        duration_s=outcome.waited_s,
                        detail=outcome.reason,
                    )
                )
                self._raise_result(
                    state,
                    DeviceConnectionError(
                        outcome.reason
                        or "the controller did not become reachable after reboot",
                        stage="reboot",
                    ),
                    FailurePhase.REBOOT,
                    state.modules,
                )
            state.log.emit(
                ProgressEvent(
                    name="reboot.ready",
                    stage="reboot",
                    duration_s=outcome.waited_s,
                )
            )

        state.log.emit(
            ProgressEvent(
                name="stage.start",
                stage="verification",
                detail="re-reading all module versions",
            )
        )

        # 复检：重读六类版本；必要时临时置高 CO0，失败保留已安装模块结果。
        verified = self._phase(
            state,
            "verification",
            FailurePhase.VERIFICATION,
            lambda: self._verification.verify(
                state.session,
                plan,
                output_control=state.session.verification_output,
            ),
            lambda _error: state.modules,
        )

        # 复检会重建 ModuleResult；把安装阶段保留下来的设备输出并回去，
        # 否则成功设备的 output_tail 会在最终报告里丢失。
        verified = _with_output_tails(verified, state.modules)
        mismatched = [module for module in verified if module.state is ModuleState.FAILED]
        if mismatched:
            state.log.emit(
                ProgressEvent(
                    name="verification.failed",
                    level="warning",
                    stage="verification",
                    detail=", ".join(module.item.value for module in mismatched),
                    fields=(("mismatched", str(len(mismatched))),),
                )
            )
            self._raise_result(
                state,
                VerificationError(_verification_message(mismatched), stage="verification"),
                FailurePhase.VERIFICATION,
                verified,
            )
        state.log.emit(ProgressEvent(name="verification.ok", stage="verification"))

        warnings = self._cleanup(
            state.session,
            state.request,
            plan,
            run,
            state.cancellation,
        )
        for warning in warnings:
            state.log.emit(
                ProgressEvent(
                    name="cleanup.warning",
                    level="warning",
                    stage="cleanup",
                    detail=warning,
                )
            )
        if not warnings:
            state.log.emit(ProgressEvent(name="cleanup.done", stage="cleanup"))
        notes = list(warnings)
        if state.request.skip_controller_reboot:
            notes.append("controller reboot skipped by request")
        return self._results.success_device(
            state.ip,
            verified,
            started_at=state.started,
            message="; ".join(notes) if notes else None,
            identity=plan.device,
        )

    def _phase(
        self,
        state: _DeviceRun,
        stage: str,
        phase: FailurePhase,
        work: Callable[[], T],
        modules: Callable[[UpgradeAbort], tuple[ModuleResult, ...]],
    ) -> T:
        """运行一个阶段；``UpgradeAbort`` 统一转成设备结果并停止 lifecycle。"""
        try:
            return work()
        except UpgradeAbort as error:
            self._fail(state, stage, error, phase, modules(error))

    def _fail(
        self,
        state: _DeviceRun,
        stage: str,
        error: UpgradeAbort,
        phase: FailurePhase,
        modules: tuple[ModuleResult, ...],
    ) -> NoReturn:
        """记录阶段 WARNING，再把中止映射成设备结果。"""
        _log_abort(state.log, stage, error)
        self._raise_result(state, error, phase, modules)

    def _raise_result(
        self,
        state: _DeviceRun,
        error: UpgradeAbort,
        phase: FailurePhase,
        modules: tuple[ModuleResult, ...],
    ) -> NoReturn:
        """构造设备失败结果并终止当前 lifecycle。"""
        raise _PhaseFailed(
            self._results.failure_device(
                state.ip,
                error,
                phase=phase,
                modules=modules,
                started_at=state.started,
                identity=state.plan.device if state.plan is not None else error.device,
            )
        )

    def _cancel_before_lock(self, state: _DeviceRun, plan: UpgradePlan) -> None:
        """写阶段入口的取消检查；取消时不得先创建设备锁。"""
        try:
            state.cancellation.raise_if_cancelled("lock")
        except UpgradeCancelled as error:
            state.log.emit(
                ProgressEvent(
                    name="stage.cancelled",
                    level="warning",
                    stage="lock",
                    detail="cancellation requested before the device lock; no write performed",
                )
            )
            self._raise_result(state, error, FailurePhase.LOCK, _not_started_modules(plan))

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
                code = f" [{step.error_code.value}]" if step.error_code is not None else ""
                warnings.append(
                    f"post-verification cleanup step {step.name!r} failed{code}: "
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
            current_axis_versions=planned.axis_versions,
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
            current_axis_versions=planned.axis_versions,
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
                    current_axis_versions=planned.axis_versions,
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
        current_axis_versions=planned.axis_versions,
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
