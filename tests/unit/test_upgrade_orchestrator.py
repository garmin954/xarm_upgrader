"""``UpgradeOrchestrator`` 的单设备生命周期测试。

用注入的替身服务验证顺序与分支：前置 → 加锁 → 模块 → 单次重启 → 复检 →
清理。不连接设备、不重启、不执行任何安装。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from xarm_upgrader.application.device_upgrade_runner import DeviceUpgradeRunner
from xarm_upgrader.application.models import BatchRequest, DeviceUpgradeRun, ModuleRun
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.application.reboot_service import RebootOutcome, RebootService
from xarm_upgrader.application.result_service import ResultService
from xarm_upgrader.application.upgrade_orchestrator import UpgradeOrchestrator
from xarm_upgrader.application.verification_service import VerificationService
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import ConnectionError as DeviceConnectionError
from xarm_upgrader.domain.exceptions import (
    DeviceBusyError,
    DeviceIdentityError,
    DeviceReadError,
    FlashProtocolError,
    UpgradeCancelled,
)
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.results import ModuleResult
from xarm_upgrader.domain.models.upgrade import InstallReport, InstallStep, UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version

IP = "192.168.1.76"

from tests.support import BASE_CONFIG, RecordingProgressReporter  # noqa: E402


class RecordingCancellation:
    @property
    def is_cancelled(self) -> bool:
        return False

    def raise_if_cancelled(self, stage: str) -> None:
        del stage


class StageCancelling:
    """在指定 stage 首次被检查时置位并抛出，模拟期间的 Ctrl+C。"""

    def __init__(self, stage: str) -> None:
        self.stage = stage
        self.cancelled = False
        self.checked: list[str] = []

    @property
    def is_cancelled(self) -> bool:
        return self.cancelled

    def raise_if_cancelled(self, stage: str) -> None:
        self.checked.append(stage)
        if stage == self.stage:
            self.cancelled = True
            raise UpgradeCancelled("operator pressed Ctrl+C", stage=stage)


def _device() -> DeviceInfo:
    return DeviceInfo(
        ip=IP,
        arm_sn="XS130512345678",
        arm_model=ArmModel.XS1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=Architecture.AARCH64,
        axis_count=7,
        device_type=7,
    )


def _plan(*, ready: bool = True) -> UpgradePlan:
    items = tuple(
        UpgradeItem(
            item=item,
            target_version=Version.parse("5.0.19"),
            current_version=Version.parse("5.0.14"),
            state=ModuleState.READY if ready else ModuleState.SKIPPED,
        )
        for item in (UpgradeItemType.FIRMWARE, UpgradeItemType.SAFE)
    )
    return UpgradePlan(
        device=_device(),
        items=items,
        versions=DeviceVersions(firmware=Version.parse("2.7.110")),
        requires_reboot=ready,
    )


class FakeSession:
    def __init__(
        self,
        *,
        lock_error: Exception | None = None,
        lock_release_error: BaseException | None = None,
    ) -> None:
        self.ip = IP
        self.calls: list[str] = []
        self._lock_error = lock_error
        self.lock_release_error = lock_release_error
        self.verification_output: object | None = None

    def acquire_upgrade_lock(self) -> None:
        self.calls.append("acquire_upgrade_lock")
        if self._lock_error is not None:
            raise self._lock_error

    def close(self) -> None:
        self.calls.append("close")


class FakePreflight:
    def __init__(self, *, plan: UpgradePlan | None = None, error: Exception | None = None) -> None:
        self._plan = plan
        self._error = error
        self.calls = 0

    def build_plan(self, session: Any, request: Any) -> UpgradePlan:
        del session, request
        self.calls += 1
        if self._error is not None:
            raise self._error
        assert self._plan is not None
        return self._plan


class FakeRunner:
    def __init__(
        self,
        run: DeviceUpgradeRun | None = None,
        *,
        error: Exception | None = None,
        cleanup_steps: tuple[InstallStep, ...] = (),
        cleanup_error: Exception | None = None,
    ) -> None:
        self._run = run
        self._error = error
        self._cleanup_steps = cleanup_steps
        self._cleanup_error = cleanup_error
        self.run_calls: list[Any] = []
        self.cleanup_calls: list[Any] = []

    def run(self, session: Any, request: Any, plan: Any, *, cancellation: Any) -> DeviceUpgradeRun:
        del cancellation
        self.run_calls.append((session, plan))
        if self._error is not None:
            raise self._error
        assert self._run is not None
        return self._run

    def cleanup_after_verification(
        self, session: Any, request: Any, plan: Any, run: DeviceUpgradeRun, *, cancellation: Any
    ) -> tuple[InstallStep, ...]:
        del cancellation
        self.cleanup_calls.append((session, run))
        if self._cleanup_error is not None:
            raise self._cleanup_error
        return self._cleanup_steps


class FakeReboot:
    def __init__(
        self,
        *,
        ready: bool = True,
        error: Exception | None = None,
    ) -> None:
        self._ready = ready
        self._error = error
        self.calls: list[float] = []

    def reboot_once_and_wait(self, session: Any, *, timeout_s: float, cancellation: Any = None):
        del session, cancellation
        self.calls.append(timeout_s)
        if self._error is not None:
            raise self._error
        return RebootOutcome(
            attempted=True,
            ready=self._ready,
            waited_s=1.0,
            reason=None if self._ready else "device did not become reachable",
        )


class FakeVerification:
    def __init__(self, results: tuple[ModuleResult, ...] | None = None) -> None:
        self._results = results
        self.calls = 0
        self.output_controls: list[Any] = []

    def verify(
        self,
        session: Any,
        plan: Any,
        *,
        output_control: Any = None,
    ) -> tuple[ModuleResult, ...]:
        del session, plan
        self.calls += 1
        self.output_controls.append(output_control)
        assert self._results is not None
        return self._results


def _orchestrator(
    *,
    preflight: FakePreflight | None = None,
    runner: FakeRunner | None = None,
    reboot: FakeReboot | None = None,
    verification: FakeVerification | None = None,
    reporter: RecordingProgressReporter | None = None,
) -> tuple[UpgradeOrchestrator, FakePreflight, FakeRunner, FakeReboot, FakeVerification]:
    preflight = preflight or FakePreflight(plan=_plan())
    runner = runner or FakeRunner(
        DeviceUpgradeRun(
            modules=(
                ModuleRun(item=UpgradeItemType.FIRMWARE, state=ModuleState.INSTALLED),
                ModuleRun(item=UpgradeItemType.SAFE, state=ModuleState.INSTALLED),
            )
        )
    )
    reboot = reboot or FakeReboot()
    verification = verification or FakeVerification(
        (
            ModuleResult(item=UpgradeItemType.FIRMWARE, state=ModuleState.VERIFIED),
            ModuleResult(item=UpgradeItemType.SAFE, state=ModuleState.VERIFIED),
        )
    )
    orchestrator = UpgradeOrchestrator(
        preflight=preflight,  # type: ignore[arg-type]
        runner=runner,  # type: ignore[arg-type]
        reboot=reboot,  # type: ignore[arg-type]
        verification=verification,  # type: ignore[arg-type]
        results=ResultService(),
        **({"reporter": reporter} if reporter is not None else {}),
    )
    return orchestrator, preflight, runner, reboot, verification


def _request(config_file: Path) -> BatchRequest:
    return BatchRequest(ips=(IP,), config=load_config(config_file))


# ---------------------------------------------------------------------------
# 全部跳过
# ---------------------------------------------------------------------------


def test_no_upgrade_required_skips_lock_reboot_and_verification(
    config_file: Path,
) -> None:
    orchestrator, _preflight, runner, reboot, verification = _orchestrator(
        preflight=FakePreflight(plan=_plan(ready=False))
    )
    session = FakeSession()

    result = orchestrator.upgrade_device(
        session, _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.NO_UPGRADE_REQUIRED
    assert session.calls == [], "全部跳过时不得获取设备锁"
    assert runner.run_calls == []
    assert reboot.calls == []
    assert verification.calls == 0
    assert [module.state for module in result.modules] == [ModuleState.SKIPPED] * 2


# ---------------------------------------------------------------------------
# 成功路径
# ---------------------------------------------------------------------------


def test_success_acquires_lock_reboots_once_and_verifies(config_file: Path) -> None:
    orchestrator, _, runner, reboot, verification = _orchestrator()
    session = FakeSession()

    result = orchestrator.upgrade_device(
        session, _request(config_file), cancellation=RecordingCancellation()
    )

    assert session.calls == ["acquire_upgrade_lock"]
    assert len(runner.run_calls) == 1
    assert len(reboot.calls) == 1, "整机重启只能发生一次"
    assert verification.calls == 1
    assert result.state is DeviceState.SUCCESS
    assert all(module.state is ModuleState.VERIFIED for module in result.modules)
    assert result.arm_sn == "XS130512345678"
    assert result.arm_model is ArmModel.XS1305
    assert result.xarm_type == "xarm7"
    assert result.controller_sn == "DG100022050L01"


def test_skip_controller_reboot_verifies_without_rebooting(config_file: Path) -> None:
    reporter = RecordingProgressReporter()
    orchestrator, _, _, reboot, verification = _orchestrator(reporter=reporter)
    request = BatchRequest(
        ips=(IP,),
        config=load_config(config_file),
        skip_controller_reboot=True,
    )

    result = orchestrator.upgrade_device(
        FakeSession(), request, cancellation=RecordingCancellation()
    )

    assert reboot.calls == []
    assert verification.calls == 1
    assert result.state is DeviceState.SUCCESS
    assert "controller reboot skipped by request" in (result.message or "")
    assert any(event.name == "reboot.skipped" for event in reporter.events)
    assert all(event.name != "reboot.sending" for event in reporter.events)


def test_skip_controller_reboot_still_checks_cancellation_before_verification(
    config_file: Path,
) -> None:
    orchestrator, _, _, reboot, verification = _orchestrator()
    request = BatchRequest(
        ips=(IP,),
        config=load_config(config_file),
        skip_controller_reboot=True,
    )

    result = orchestrator.upgrade_device(
        FakeSession(), request, cancellation=StageCancelling("reboot")
    )

    assert result.state is DeviceState.STOPPED
    assert reboot.calls == []
    assert verification.calls == 0


def test_no_upgrade_result_carries_device_identity(config_file: Path) -> None:
    orchestrator, _preflight, _runner, _reboot, _verification = _orchestrator(
        preflight=FakePreflight(plan=_plan(ready=False))
    )

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.NO_UPGRADE_REQUIRED
    assert result.arm_sn == "XS130512345678"
    assert result.arm_model is ArmModel.XS1305
    assert result.controller_sn == "DG100022050L01"


def test_failure_after_preflight_keeps_device_identity(config_file: Path) -> None:
    orchestrator, _preflight, _runner, _reboot, _verification = _orchestrator()

    result = orchestrator.upgrade_device(
        FakeSession(lock_error=DeviceBusyError("held", stage="lock")),
        _request(config_file),
        cancellation=RecordingCancellation(),
    )

    assert result.state is DeviceState.BLOCKED
    assert result.arm_sn == "XS130512345678"
    assert result.arm_model is ArmModel.XS1305
    assert result.controller_sn == "DG100022050L01"


def test_servo_planned_axis_versions_survive_lock_failure(config_file: Path) -> None:
    axis_versions = (
        AxisVersion(axis=1, version=Version.parse("5.0.14")),
        AxisVersion(axis=2, version=Version.parse("5.0.14")),
    )
    plan = UpgradePlan(
        device=_device(),
        items=(
            UpgradeItem(
                item=UpgradeItemType.SERVO,
                target_version=Version.parse("5.0.19"),
                current_version=Version.parse("5.0.14"),
                state=ModuleState.READY,
                axis_versions=axis_versions,
            ),
        ),
        versions=DeviceVersions(
            servo=axis_versions,
        ),
        requires_reboot=True,
    )
    orchestrator, *_ = _orchestrator(preflight=FakePreflight(plan=plan))

    result = orchestrator.upgrade_device(
        FakeSession(lock_error=DeviceBusyError("held", stage="lock")),
        _request(config_file),
        cancellation=RecordingCancellation(),
    )

    servo = result.modules[0]
    assert servo.item is UpgradeItemType.SERVO
    assert servo.state is ModuleState.PENDING
    assert servo.current_axis_versions == axis_versions


def test_verification_output_is_forwarded(config_file: Path) -> None:
    """具体会话提供的 CO0 控制必须传给 VerificationService。"""
    orchestrator, _, _, _, verification = _orchestrator()
    session = FakeSession()
    marker = object()
    session.verification_output = marker

    orchestrator.upgrade_device(
        session, _request(config_file), cancellation=RecordingCancellation()
    )

    assert verification.output_controls == [marker]


def test_success_runs_cleanup_after_verification(config_file: Path) -> None:
    orchestrator, _, runner, _, _ = _orchestrator()
    session = FakeSession()

    orchestrator.upgrade_device(
        session, _request(config_file), cancellation=RecordingCancellation()
    )

    assert len(runner.cleanup_calls) == 1


def test_cleanup_failure_does_not_fail_a_verified_device(config_file: Path) -> None:
    orchestrator, _, _, _, _ = _orchestrator(
        runner=FakeRunner(
            DeviceUpgradeRun(
                modules=(
                    ModuleRun(item=UpgradeItemType.FIRMWARE, state=ModuleState.INSTALLED),
                    ModuleRun(item=UpgradeItemType.SAFE, state=ModuleState.INSTALLED),
                )
            ),
            cleanup_error=FlashProtocolError("rm failed", stage="cleanup"),
        )
    )

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.SUCCESS
    assert "cleanup" in (result.message or "")


def test_cancellation_during_cleanup_keeps_the_verified_device_successful(
    config_file: Path,
) -> None:
    """复检已通过；此时取消只影响清理，不能把设备改成 STOPPED。"""
    orchestrator, _, _, _, _ = _orchestrator(
        runner=FakeRunner(
            DeviceUpgradeRun(
                modules=(
                    ModuleRun(item=UpgradeItemType.FIRMWARE, state=ModuleState.INSTALLED),
                    ModuleRun(item=UpgradeItemType.SAFE, state=ModuleState.INSTALLED),
                )
            ),
            cleanup_error=UpgradeCancelled("operator pressed Ctrl+C", stage="cleanup"),
        )
    )

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.SUCCESS
    assert "cleanup" in (result.message or "")


def test_failed_cleanup_step_is_reported_as_a_warning(config_file: Path) -> None:
    orchestrator, _, _, _, _ = _orchestrator(
        runner=FakeRunner(
            DeviceUpgradeRun(
                modules=(
                    ModuleRun(item=UpgradeItemType.FIRMWARE, state=ModuleState.INSTALLED),
                    ModuleRun(item=UpgradeItemType.SAFE, state=ModuleState.INSTALLED),
                )
            ),
            cleanup_steps=(
                InstallStep(
                    name="cleanup_backup",
                    exit_status=1,
                    succeeded=False,
                    message="denied",
                ),
            ),
        )
    )

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.SUCCESS
    assert "cleanup_backup" in (result.message or "")


# ---------------------------------------------------------------------------
# 失败分支
# ---------------------------------------------------------------------------


def test_preflight_identity_error_blocks_without_lock(config_file: Path) -> None:
    orchestrator, _, _, _, _ = _orchestrator(
        preflight=FakePreflight(error=DeviceIdentityError("bad sn", stage="identity"))
    )
    session = FakeSession()

    result = orchestrator.upgrade_device(
        session, _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.BLOCKED
    assert session.calls == []
    assert [module.item.value for module in result.modules] == [
        "firmware",
        "studio",
        "servo",
        "end_io",
        "safe",
        "pwr",
    ]
    assert all(module.state is ModuleState.PENDING for module in result.modules)
    assert result.modules[0].target_version is not None
    assert result.modules[0].target_version.normalized == "2.8.2"


def test_preflight_failure_keeps_identity_read_before_the_error(config_file: Path) -> None:
    """预检已读到身份后失败时，结果仍应带上 SN/机型/控制器信息。"""
    error = DeviceReadError("servo versions unavailable", stage="versions")
    error.device = _device()
    orchestrator, _, _, _, _ = _orchestrator(
        preflight=FakePreflight(error=error),
    )

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.BLOCKED
    assert result.arm_sn == "XS130512345678"
    assert result.arm_model is ArmModel.XS1305
    assert result.xarm_type == "xarm7"
    assert result.controller_sn == "DG100022050L01"


def test_connection_error_is_failed_not_blocked(config_file: Path) -> None:
    orchestrator, _, _, _, _ = _orchestrator(
        preflight=FakePreflight(error=DeviceConnectionError("unreachable", stage="session"))
    )

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.FAILED
    assert result.error_code is ErrorCode.CONNECTION_FAILED
    assert len(result.modules) == 6
    assert all(module.state is ModuleState.PENDING for module in result.modules)


def test_busy_lock_blocks(config_file: Path) -> None:
    orchestrator, _, runner, _, _ = _orchestrator()

    result = orchestrator.upgrade_device(
        FakeSession(lock_error=DeviceBusyError("held", stage="lock")),
        _request(config_file),
        cancellation=RecordingCancellation(),
    )

    assert result.state is DeviceState.BLOCKED
    assert runner.run_calls == []


def test_cancellation_during_lock_stops_before_modules(config_file: Path) -> None:
    """加锁阶段收到取消：STOPPED，模块全部记为未开始。"""
    cancelled = UpgradeCancelled("operator pressed Ctrl+C", stage="lock")
    orchestrator, _, runner, reboot, verification = _orchestrator()

    result = orchestrator.upgrade_device(
        FakeSession(lock_error=cancelled),
        _request(config_file),
        cancellation=RecordingCancellation(),
    )

    assert result.state is DeviceState.STOPPED
    assert runner.run_calls == []
    assert reboot.calls == []
    assert verification.calls == 0
    assert [module.state for module in result.modules] == [ModuleState.PENDING] * 2


def test_cancellation_raised_by_runner_stops_without_reboot(config_file: Path) -> None:
    """模块执行器直接抛取消：STOPPED，不重启、不复检。"""
    cancelled = UpgradeCancelled("operator pressed Ctrl+C", stage="firmware")
    orchestrator, _, _, reboot, verification = _orchestrator(runner=FakeRunner(error=cancelled))

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.STOPPED
    assert reboot.calls == []
    assert verification.calls == 0
    assert [module.state for module in result.modules] == [ModuleState.PENDING] * 2


def test_module_failure_prevents_reboot(config_file: Path) -> None:
    failure = FlashProtocolError("ALL_SUCCEED_FLAG:F reported", stage="flash")
    orchestrator, _, _, reboot, verification = _orchestrator(
        runner=FakeRunner(
            DeviceUpgradeRun(
                modules=(
                    ModuleRun(item=UpgradeItemType.FIRMWARE, state=ModuleState.INSTALLED),
                    ModuleRun(item=UpgradeItemType.SAFE, state=ModuleState.FAILED),
                ),
                failure=failure,
            )
        )
    )

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.FAILED
    assert result.error_code is ErrorCode.FLASH_PROTOCOL_FAILED
    assert reboot.calls == [], "失败后不得重启控制器"
    assert verification.calls == 0


def test_unexecuted_modules_are_recorded_as_pending(config_file: Path) -> None:
    orchestrator, _, _, _, _ = _orchestrator(
        runner=FakeRunner(
            DeviceUpgradeRun(
                modules=(ModuleRun(item=UpgradeItemType.FIRMWARE, state=ModuleState.INSTALLED),),
                failure=FlashProtocolError("boom", stage="flash"),
            )
        )
    )

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    pending = [module for module in result.modules if module.state is ModuleState.PENDING]
    assert [module.item for module in pending] == [UpgradeItemType.SAFE]


def test_cancellation_before_lock_stops_without_locking(config_file: Path) -> None:
    """预检期间收到取消：不得先加锁再停，直接在写阶段入口前 STOPPED。"""
    orchestrator, _, runner, reboot, verification = _orchestrator()
    session = FakeSession()
    cancellation = StageCancelling("lock")

    result = orchestrator.upgrade_device(session, _request(config_file), cancellation=cancellation)

    assert result.state is DeviceState.STOPPED
    assert session.calls == [], "取消后不得创建设备锁"
    assert runner.run_calls == []
    assert reboot.calls == []
    assert verification.calls == 0


def test_cancellation_during_modules_stops_without_reboot(config_file: Path) -> None:
    cancelled = UpgradeCancelled("operator pressed Ctrl+C", stage="safe")
    orchestrator, _, _, reboot, _ = _orchestrator(
        runner=FakeRunner(
            DeviceUpgradeRun(
                modules=(ModuleRun(item=UpgradeItemType.SAFE, state=ModuleState.STOPPED),),
                failure=cancelled,
            )
        )
    )

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.STOPPED
    assert reboot.calls == []


def test_cancellation_before_reboot_stops_without_reboot(config_file: Path) -> None:
    orchestrator, _, _, _, _ = _orchestrator(
        reboot=FakeReboot(error=UpgradeCancelled("cancelled", stage="reboot"))
    )

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.STOPPED


def test_cancellation_during_verification_stops_and_preserves_module_results(
    config_file: Path,
) -> None:
    """复检期间取消同样不是设备失败，且已安装的模块明细必须保留。"""

    class CancellingVerification:
        def verify(
            self,
            session: Any,
            plan: Any,
            *,
            output_control: Any = None,
        ) -> tuple[ModuleResult, ...]:
            del session, plan, output_control
            raise UpgradeCancelled("operator pressed Ctrl+C", stage="verification")

    orchestrator, _, _, _, _ = _orchestrator()
    orchestrator._verification = CancellingVerification()  # type: ignore[assignment]

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.STOPPED
    assert [module.item for module in result.modules] == [
        UpgradeItemType.FIRMWARE,
        UpgradeItemType.SAFE,
    ]
    assert all(module.state is ModuleState.INSTALLED for module in result.modules)


def test_success_preserves_device_output_tail(config_file: Path) -> None:
    """复检会重建模块结果；安装阶段记录的输出尾部必须合并回去。"""
    now = datetime.now(timezone.utc)
    firmware_report = InstallReport(
        item=UpgradeItemType.FIRMWARE,
        started_at=now,
        finished_at=now,
        package_path=Path("firmware.tar.gz"),
        output_tail=("controller_is_exists: 1",),
    )
    orchestrator, _, _, _, _ = _orchestrator(
        runner=FakeRunner(
            DeviceUpgradeRun(
                modules=(
                    ModuleRun(
                        item=UpgradeItemType.FIRMWARE,
                        state=ModuleState.INSTALLED,
                        report=firmware_report,
                    ),
                    ModuleRun(item=UpgradeItemType.SAFE, state=ModuleState.INSTALLED),
                )
            )
        )
    )

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    firmware = next(module for module in result.modules if module.item is UpgradeItemType.FIRMWARE)
    assert firmware.output_tail == ("controller_is_exists: 1",)
    assert result.state is DeviceState.SUCCESS


def test_reboot_not_ready_fails(config_file: Path) -> None:
    orchestrator, _, _, _, verification = _orchestrator(reboot=FakeReboot(ready=False))

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.FAILED
    assert result.error_code is ErrorCode.CONNECTION_FAILED
    assert verification.calls == 0, "设备没回来时不得进入复检"


def test_lock_release_failure_is_surfaced_on_success(config_file: Path) -> None:
    """重启前放锁失败不能让结果看起来毫无警告。"""
    reporter = RecordingProgressReporter()
    orchestrator, *_ = _orchestrator(reporter=reporter)
    session = FakeSession(lock_release_error=DeviceBusyError("rm failed", stage="lock"))

    result = orchestrator.upgrade_device(
        session, _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.SUCCESS
    assert "releasing the device lock before reboot failed" in (result.message or "")
    assert "removed manually" in (result.message or "")
    assert any(
        record.level == "warning" and "lock" in record.message for record in reporter.records
    )
    assert any(
        event.name == "lock.release_failed" and event.level == "warning"
        for event in reporter.events
    )
    assert all(record.level != "error" for record in reporter.records)


def test_lock_release_failure_is_surfaced_when_reboot_fails(config_file: Path) -> None:
    """重启失败路径同样必须带出锁残留警告，且保留原失败原因。"""
    orchestrator, *_ = _orchestrator(reboot=FakeReboot(ready=False))
    session = FakeSession(lock_release_error=OSError("channel died"))

    result = orchestrator.upgrade_device(
        session, _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.FAILED
    assert "did not become reachable" in (result.message or "")
    assert "releasing the device lock before reboot failed" in (result.message or "")


def test_verification_mismatch_fails(config_file: Path) -> None:
    orchestrator, _, _, _, _ = _orchestrator(
        verification=FakeVerification(
            (
                ModuleResult(
                    item=UpgradeItemType.FIRMWARE,
                    state=ModuleState.FAILED,
                    error_code=ErrorCode.VERIFICATION_FAILED,
                    message="firmware is 2.7.110 after the reboot, expected 2.8.2",
                ),
            )
        )
    )

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.FAILED
    assert result.error_code is ErrorCode.VERIFICATION_FAILED
    assert "2.7.110" in (result.message or "")


def test_verification_read_error_fails(config_file: Path) -> None:
    class RaisingVerification:
        def verify(
            self,
            session: Any,
            plan: Any,
            *,
            output_control: Any = None,
        ) -> tuple[ModuleResult, ...]:
            del session, plan, output_control
            raise DeviceConnectionError("lost the device after reboot", stage="verification")

    orchestrator, _, _, _, _ = _orchestrator()
    orchestrator._verification = RaisingVerification()  # type: ignore[assignment]

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.FAILED
    # 复检抛异常时仍必须保留已执行的模块结果，否则无法判断烧写是否完成。
    assert [module.item for module in result.modules] == [
        UpgradeItemType.FIRMWARE,
        UpgradeItemType.SAFE,
    ]
    assert all(module.state is ModuleState.INSTALLED for module in result.modules)


# ---------------------------------------------------------------------------
# 失败日志级别：阶段 WARNING，设备级 ERROR 由批次层输出
# ---------------------------------------------------------------------------


def test_preflight_failure_is_logged_as_warning(config_file: Path) -> None:
    reporter = RecordingProgressReporter()
    orchestrator, *_ = _orchestrator(
        preflight=FakePreflight(error=DeviceIdentityError("bad identity", stage="identity")),
        reporter=reporter,
    )

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.BLOCKED
    assert any(
        record.level == "warning" and "preflight failed" in record.message
        for record in reporter.records
    )
    assert all(record.level != "error" for record in reporter.records)
    failure = next(event for event in reporter.events if event.name == "stage.failed")
    assert failure.stage == "preflight"
    assert failure.error_code == "DEVICE_IDENTITY_INVALID"


def test_reboot_timeout_is_logged_as_warning(config_file: Path) -> None:
    reporter = RecordingProgressReporter()
    orchestrator, *_ = _orchestrator(reboot=FakeReboot(ready=False), reporter=reporter)

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.FAILED
    assert any(
        record.level == "warning" and "did not become ready" in record.message
        for record in reporter.records
    )
    assert all(record.level != "error" for record in reporter.records)


def test_verification_mismatch_is_logged_as_warning(config_file: Path) -> None:
    reporter = RecordingProgressReporter()
    verification = FakeVerification(
        (
            ModuleResult(
                item=UpgradeItemType.FIRMWARE,
                state=ModuleState.FAILED,
                message="firmware is 2.7.110 after the reboot",
            ),
            ModuleResult(item=UpgradeItemType.SAFE, state=ModuleState.VERIFIED),
        )
    )
    orchestrator, *_ = _orchestrator(verification=verification, reporter=reporter)

    result = orchestrator.upgrade_device(
        FakeSession(), _request(config_file), cancellation=RecordingCancellation()
    )

    assert result.state is DeviceState.FAILED
    assert any(
        record.level == "warning" and "did not match the target" in record.message
        for record in reporter.records
    )
    assert all(record.level != "error" for record in reporter.records)


# ---------------------------------------------------------------------------
# 真实服务的构造检查
# ---------------------------------------------------------------------------


def test_orchestrator_accepts_the_real_service_classes() -> None:
    orchestrator = UpgradeOrchestrator(
        preflight=PreflightService(),
        runner=DeviceUpgradeRunner(create_upgraders_for_test()),
        reboot=RebootService(),
        verification=VerificationService(),
        results=ResultService(),
    )
    assert orchestrator is not None


def create_upgraders_for_test():
    from xarm_upgrader.upgrades.registry import create_upgraders

    return create_upgraders()


def test_base_config_is_used_by_this_file() -> None:
    assert "retry = 1" in BASE_CONFIG
