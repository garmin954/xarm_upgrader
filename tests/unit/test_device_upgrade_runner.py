"""``DeviceUpgradeRunner`` 的固定顺序与失败隔离测试。

不执行任何真实安装：升级器被替换成记录调用顺序的替身。本文件只验证
**编排语义**（顺序、停止、跳过、取消、上下文来源），各模块自身的正确性
由 ``test_driver_upgraders.py`` / ``test_firmware_upgrader.py`` 等覆盖。
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.support import BASE_CONFIG, RecordingProgressReporter
from xarm_upgrader.application.device_upgrade_runner import DeviceUpgradeRunner
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.config.constants import COMMAND_TIMEOUT_S, FLASH_RETRY
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import (
    FlashProtocolError,
    ModuleInstallError,
    StateTransitionError,
    UpgradeCancelled,
)
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import (
    InstallReport,
    InstallStep,
    UpgradeContext,
    UpgradeItem,
    UpgradePlan,
)
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.base import BaseUpgrader

IP = "192.168.1.76"


class RecordingCancellation:
    """可编程取消令牌：在指定阶段抛 ``UpgradeCancelled``。"""

    def __init__(self, *, cancel_at: str | None = None) -> None:
        self.cancel_at = cancel_at
        self.checked: list[str] = []

    @property
    def is_cancelled(self) -> bool:
        return self.cancel_at is not None

    def raise_if_cancelled(self, stage: str) -> None:
        self.checked.append(stage)
        if self.cancel_at == stage:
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


def _package(item: UpgradeItemType, tmp_path: Path) -> Package:
    path = tmp_path / f"{item.value}.bin"
    path.write_bytes(b"binary")
    return Package(item=item, version=Version.parse("5.0.19"), path=path)


def _report(
    item: UpgradeItemType,
    *,
    failed: bool = False,
    error_code: ErrorCode = ErrorCode.FLASH_PROTOCOL_FAILED,
    output_tail: tuple[str, ...] = (),
    steps: tuple[InstallStep, ...] = (),
) -> InstallReport:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    if failed:
        return InstallReport(
            item=item,
            started_at=now,
            finished_at=now,
            package_path=Path("x.bin"),
            steps=steps,
            failure_step="flash",
            error_code=error_code,
            reason="ALL_SUCCEED_FLAG:F reported",
            output_tail=output_tail,
        )
    return InstallReport(
        item=item,
        started_at=now,
        finished_at=now,
        package_path=Path("x.bin"),
        steps=steps,
        output_tail=output_tail,
    )


class RecordingUpgrader(BaseUpgrader):
    """记录调用并返回预置结果；可选直接抛异常。"""

    def __init__(
        self,
        item: UpgradeItemType,
        *,
        calls: list[UpgradeItemType],
        fail: bool = False,
        raise_error: Exception | None = None,
        contexts: list[UpgradeContext] | None = None,
        output_tail: tuple[str, ...] = (),
        steps: tuple[InstallStep, ...] = (),
    ) -> None:
        self.item = item
        self._calls = calls
        self._fail = fail
        self._raise = raise_error
        self._contexts = contexts if contexts is not None else []
        self._output_tail = output_tail
        self._steps = steps

    def install(
        self,
        device: Any,
        context: UpgradeContext,
        package: Package,
    ) -> InstallReport:
        del device
        self._calls.append(self.item)
        self._contexts.append(context)
        if self._raise is not None:
            raise self._raise
        return _report(
            self.item,
            failed=self._fail,
            output_tail=self._output_tail,
            steps=self._steps,
        )


def _upgraders(
    calls: list[UpgradeItemType],
    *,
    failing: UpgradeItemType | None = None,
    raising: tuple[UpgradeItemType, Exception] | None = None,
    contexts: list[UpgradeContext] | None = None,
    output_tail: tuple[str, ...] = (),
    steps: tuple[InstallStep, ...] = (),
) -> list[BaseUpgrader]:
    return [
        RecordingUpgrader(
            item,
            calls=calls,
            fail=item is failing,
            raise_error=raising[1] if raising and raising[0] is item else None,
            contexts=contexts,
            output_tail=output_tail,
            steps=steps,
        )
        for item in (
            UpgradeItemType.FIRMWARE,
            UpgradeItemType.STUDIO,
            UpgradeItemType.SERVO,
            UpgradeItemType.END_IO,
            UpgradeItemType.SAFE,
            UpgradeItemType.PWR,
        )
    ]


def _plan(
    tmp_path: Path,
    *,
    ready: tuple[UpgradeItemType, ...],
    skipped: tuple[UpgradeItemType, ...] = (),
    versions: DeviceVersions | None = None,
) -> UpgradePlan:
    items: list[UpgradeItem] = []
    for item in (
        UpgradeItemType.FIRMWARE,
        UpgradeItemType.STUDIO,
        UpgradeItemType.SERVO,
        UpgradeItemType.END_IO,
        UpgradeItemType.SAFE,
        UpgradeItemType.PWR,
    ):
        if item in ready:
            items.append(
                UpgradeItem(
                    item=item,
                    target_version=Version.parse("5.0.19"),
                    package=_package(item, tmp_path),
                    state=ModuleState.READY,
                )
            )
        elif item in skipped:
            items.append(
                UpgradeItem(
                    item=item,
                    target_version=Version.parse("5.0.19"),
                    state=ModuleState.SKIPPED,
                )
            )
    return UpgradePlan(
        device=_device(),
        items=tuple(items),
        versions=versions if versions is not None else DeviceVersions(),
    )


def _request(config_file: Path) -> BatchRequest:
    return BatchRequest(ips=(IP,), config=load_config(config_file))


# ---------------------------------------------------------------------------
# 顺序
# ---------------------------------------------------------------------------


def test_modules_run_in_plan_order(tmp_path: Path, config_file: Path) -> None:
    calls: list[UpgradeItemType] = []
    runner = DeviceUpgradeRunner(_upgraders(calls))
    plan = _plan(tmp_path, ready=tuple(UpgradeItemType))

    result = runner.run(
        object(),  # type: ignore[arg-type]
        _request(config_file),
        plan,
        cancellation=RecordingCancellation(),
    )

    assert calls == [
        UpgradeItemType.FIRMWARE,
        UpgradeItemType.STUDIO,
        UpgradeItemType.SERVO,
        UpgradeItemType.END_IO,
        UpgradeItemType.SAFE,
        UpgradeItemType.PWR,
    ]
    assert result.succeeded is True
    assert [module.state for module in result.modules] == [ModuleState.INSTALLED] * 6


def test_runner_does_not_reorder_plan_items(tmp_path: Path, config_file: Path) -> None:
    """执行顺序完全取自计划；runner 不读配置的 items，也不自己排序。"""
    calls: list[UpgradeItemType] = []
    runner = DeviceUpgradeRunner(_upgraders(calls))
    # 手工构造逆序计划：runner 必须照它的顺序执行，而不是按 UPGRADE_ORDER 重排。
    items = tuple(
        UpgradeItem(
            item=item,
            target_version=Version.parse("5.0.19"),
            package=_package(item, tmp_path),
            state=ModuleState.READY,
        )
        for item in (UpgradeItemType.PWR, UpgradeItemType.FIRMWARE)
    )
    plan = UpgradePlan(device=_device(), items=items)

    runner.run(
        object(),  # type: ignore[arg-type]
        _request(config_file),
        plan,
        cancellation=RecordingCancellation(),
    )

    assert calls == [UpgradeItemType.PWR, UpgradeItemType.FIRMWARE]


def test_skipped_modules_are_not_installed(tmp_path: Path, config_file: Path) -> None:
    calls: list[UpgradeItemType] = []
    runner = DeviceUpgradeRunner(_upgraders(calls))
    plan = _plan(
        tmp_path,
        ready=(UpgradeItemType.FIRMWARE,),
        skipped=(UpgradeItemType.STUDIO,),
    )

    result = runner.run(
        object(),  # type: ignore[arg-type]
        _request(config_file),
        plan,
        cancellation=RecordingCancellation(),
    )

    assert calls == [UpgradeItemType.FIRMWARE]
    assert result.modules[0].state is ModuleState.INSTALLED
    assert result.modules[1].state is ModuleState.SKIPPED


# ---------------------------------------------------------------------------
# 失败隔离
# ---------------------------------------------------------------------------


def test_first_failure_stops_remaining_modules(tmp_path: Path, config_file: Path) -> None:
    calls: list[UpgradeItemType] = []
    runner = DeviceUpgradeRunner(_upgraders(calls, failing=UpgradeItemType.SERVO))
    plan = _plan(tmp_path, ready=tuple(UpgradeItemType))

    result = runner.run(
        object(),  # type: ignore[arg-type]
        _request(config_file),
        plan,
        cancellation=RecordingCancellation(),
    )

    assert calls == [
        UpgradeItemType.FIRMWARE,
        UpgradeItemType.STUDIO,
        UpgradeItemType.SERVO,
    ], "失败后不得继续后续模块"
    assert result.succeeded is False
    assert result.modules[-1].state is ModuleState.FAILED
    assert isinstance(result.failure, ModuleInstallError)
    assert result.failure.item is UpgradeItemType.SERVO


def test_failure_preserves_the_underlying_error_code(tmp_path: Path, config_file: Path) -> None:
    """批次汇总必须能区分"烧写失败"与"固件安装失败"，不能被压成通用码。"""
    calls: list[UpgradeItemType] = []
    runner = DeviceUpgradeRunner(_upgraders(calls, failing=UpgradeItemType.END_IO))

    result = runner.run(
        object(),  # type: ignore[arg-type]
        _request(config_file),
        _plan(tmp_path, ready=tuple(UpgradeItemType)),
        cancellation=RecordingCancellation(),
    )

    assert result.failure is not None
    assert result.failure.code is ErrorCode.FLASH_PROTOCOL_FAILED


def test_upgrader_exception_becomes_a_failed_module(tmp_path: Path, config_file: Path) -> None:
    """升级器直接抛异常时也要产出报告，不能只留下一个异常对象。"""
    calls: list[UpgradeItemType] = []
    runner = DeviceUpgradeRunner(
        _upgraders(
            calls,
            raising=(UpgradeItemType.SAFE, FlashProtocolError("boom", stage="flash")),
        )
    )

    result = runner.run(
        object(),  # type: ignore[arg-type]
        _request(config_file),
        _plan(tmp_path, ready=tuple(UpgradeItemType)),
        cancellation=RecordingCancellation(),
    )

    failed = result.modules[-1]
    assert failed.state is ModuleState.FAILED
    assert failed.report is not None
    assert failed.report.failure_step == "flash"
    assert failed.report.error_code is ErrorCode.FLASH_PROTOCOL_FAILED
    assert result.failure is not None and result.failure.code is ErrorCode.FLASH_PROTOCOL_FAILED


def test_success_does_not_reboot_or_acquire_lock(tmp_path: Path, config_file: Path) -> None:
    """runner 不重启、不碰设备锁；那些属于编排层。"""
    calls: list[UpgradeItemType] = []
    runner = DeviceUpgradeRunner(_upgraders(calls))

    class StrictSession:
        ip = IP

        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"runner must not call session.{name}")

    result = runner.run(
        StrictSession(),
        _request(config_file),
        _plan(tmp_path, ready=(UpgradeItemType.FIRMWARE,)),
        cancellation=RecordingCancellation(),
    )
    assert result.succeeded is True


# ---------------------------------------------------------------------------
# 取消
# ---------------------------------------------------------------------------


def test_cancellation_before_a_module_stops_without_failure(
    tmp_path: Path, config_file: Path
) -> None:
    """取消不是设备失败：设备应记为 STOPPED，且不再执行后续模块。"""
    calls: list[UpgradeItemType] = []
    runner = DeviceUpgradeRunner(_upgraders(calls))
    cancellation = RecordingCancellation(cancel_at="safe")

    result = runner.run(
        object(),  # type: ignore[arg-type]
        _request(config_file),
        _plan(tmp_path, ready=(UpgradeItemType.FIRMWARE, UpgradeItemType.SAFE)),
        cancellation=cancellation,
    )

    assert calls == [UpgradeItemType.FIRMWARE], "取消发生在第二个模块之前"
    assert isinstance(result.failure, UpgradeCancelled)
    assert result.modules[-1].state is ModuleState.STOPPED


def test_cancellation_raised_inside_an_installer_is_stopped_not_failed(
    tmp_path: Path, config_file: Path
) -> None:
    """安装器在安全边界抛 ``UpgradeCancelled`` 时，模块记 STOPPED 而非 FAILED。

    若记成 FAILED，批次汇总会把"操作员按了 Ctrl+C"算成设备故障。
    """
    calls: list[UpgradeItemType] = []
    runner = DeviceUpgradeRunner(
        _upgraders(
            calls,
            raising=(
                UpgradeItemType.STUDIO,
                UpgradeCancelled("operator pressed Ctrl+C", stage="studio"),
            ),
        )
    )

    result = runner.run(
        object(),  # type: ignore[arg-type]
        _request(config_file),
        _plan(tmp_path, ready=tuple(UpgradeItemType)),
        cancellation=RecordingCancellation(),
    )

    assert result.modules[-1].state is ModuleState.STOPPED
    assert isinstance(result.failure, UpgradeCancelled)
    assert calls == [UpgradeItemType.FIRMWARE, UpgradeItemType.STUDIO]


def test_cancellation_is_checked_at_every_module_boundary(
    tmp_path: Path, config_file: Path
) -> None:
    calls: list[UpgradeItemType] = []
    runner = DeviceUpgradeRunner(_upgraders(calls))
    cancellation = RecordingCancellation()

    runner.run(
        object(),  # type: ignore[arg-type]
        _request(config_file),
        _plan(tmp_path, ready=(UpgradeItemType.FIRMWARE, UpgradeItemType.STUDIO)),
        cancellation=cancellation,
    )

    assert cancellation.checked == ["firmware", "studio"]


def test_skipped_module_is_not_a_cancellation_boundary(tmp_path: Path, config_file: Path) -> None:
    """跳过模块不产生 I/O，无需在它前面检查取消。"""
    calls: list[UpgradeItemType] = []
    runner = DeviceUpgradeRunner(_upgraders(calls))
    cancellation = RecordingCancellation()

    runner.run(
        object(),  # type: ignore[arg-type]
        _request(config_file),
        _plan(
            tmp_path,
            ready=(UpgradeItemType.SAFE,),
            skipped=(UpgradeItemType.FIRMWARE,),
        ),
        cancellation=cancellation,
    )

    assert cancellation.checked == ["safe"]


# ---------------------------------------------------------------------------
# 上下文
# ---------------------------------------------------------------------------


def test_context_uses_the_plan_version_snapshot(tmp_path: Path, config_file: Path) -> None:
    """安装上下文里的版本必须来自计划，安装阶段不得重新读设备。"""
    calls: list[UpgradeItemType] = []
    contexts: list[UpgradeContext] = []
    runner = DeviceUpgradeRunner(_upgraders(calls, contexts=contexts))
    snapshot = DeviceVersions(
        firmware=Version.parse("2.7.110"),
        end_io=Version.parse("3.1.6"),
    )

    runner.run(
        object(),  # type: ignore[arg-type]
        _request(config_file),
        _plan(tmp_path, ready=(UpgradeItemType.FIRMWARE,), versions=snapshot),
        cancellation=RecordingCancellation(),
    )

    assert contexts[0].versions is snapshot


def test_context_carries_config_limits(tmp_path: Path, config_file: Path) -> None:
    calls: list[UpgradeItemType] = []
    contexts: list[UpgradeContext] = []
    runner = DeviceUpgradeRunner(_upgraders(calls, contexts=contexts))
    request = _request(config_file)

    runner.run(
        object(),  # type: ignore[arg-type]
        request,
        _plan(tmp_path, ready=(UpgradeItemType.FIRMWARE,)),
        cancellation=RecordingCancellation(),
    )

    context = contexts[0]
    assert context.flash_retry == FLASH_RETRY
    assert context.command_timeout_s == COMMAND_TIMEOUT_S
    assert context.package_root == request.config.paths.package_root


def test_ready_item_without_package_is_rejected(tmp_path: Path, config_file: Path) -> None:
    """计划层保证 READY 必有包；这里再挡一次，避免把 None 传进安装器。"""
    calls: list[UpgradeItemType] = []
    runner = DeviceUpgradeRunner(_upgraders(calls))
    plan = UpgradePlan(
        device=_device(),
        items=(
            UpgradeItem(
                item=UpgradeItemType.FIRMWARE,
                target_version=Version.parse("5.0.19"),
                state=ModuleState.READY,
            ),
        ),
    )

    with pytest.raises(StateTransitionError):
        runner.run(
            object(),  # type: ignore[arg-type]
            _request(config_file),
            plan,
            cancellation=RecordingCancellation(),
        )
    assert calls == []


def test_non_ready_plan_state_is_rejected(tmp_path: Path, config_file: Path) -> None:
    calls: list[UpgradeItemType] = []
    runner = DeviceUpgradeRunner(_upgraders(calls))
    plan = UpgradePlan(
        device=_device(),
        items=(
            UpgradeItem(
                item=UpgradeItemType.FIRMWARE,
                target_version=Version.parse("5.0.19"),
                state=ModuleState.PENDING,
            ),
        ),
    )

    with pytest.raises(StateTransitionError):
        runner.run(
            object(),  # type: ignore[arg-type]
            _request(config_file),
            plan,
            cancellation=RecordingCancellation(),
        )


# ---------------------------------------------------------------------------
# 注册表完整性
# ---------------------------------------------------------------------------


def test_runner_rejects_duplicate_upgraders() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        DeviceUpgradeRunner(
            [RecordingUpgrader(UpgradeItemType.FIRMWARE, calls=[])] * 2
            + [
                RecordingUpgrader(item, calls=[])
                for item in (
                    UpgradeItemType.STUDIO,
                    UpgradeItemType.SERVO,
                    UpgradeItemType.END_IO,
                    UpgradeItemType.SAFE,
                    UpgradeItemType.PWR,
                )
            ]
        )


def test_runner_rejects_missing_upgraders() -> None:
    with pytest.raises(ValueError, match="missing"):
        DeviceUpgradeRunner([RecordingUpgrader(UpgradeItemType.FIRMWARE, calls=[])])


def test_config_fixture_enables_all_modules(config_file: Path) -> None:
    """本文件依赖 ``BASE_CONFIG`` 启用全部模块；配置变了要显式失败。"""
    config: AppConfig = load_config(config_file)
    assert len(config.common.enabled_items) == 6
    assert "flash_retry" not in BASE_CONFIG
    assert "command_timeout_s" not in BASE_CONFIG


# ---------------------------------------------------------------------------
# 进度日志
# ---------------------------------------------------------------------------


class _CollectingHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def test_runner_emits_console_progress_for_skip_and_install(
    tmp_path: Path, config_file: Path
) -> None:
    """控制台进度：跳过、开始安装、安装完成各有一条带 IP/模块的日志。"""
    from xarm_upgrader.infrastructure.logging import get_logger

    logger = get_logger()
    handler = _CollectingHandler()
    old_level = logger.level
    old_propagate = logger.propagate
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        calls: list[UpgradeItemType] = []
        runner = DeviceUpgradeRunner(_upgraders(calls))
        plan = _plan(
            tmp_path,
            ready=(UpgradeItemType.STUDIO,),
            skipped=(UpgradeItemType.FIRMWARE,),
        )
        runner.run(
            SimpleNamespace(ip=IP),  # type: ignore[arg-type]
            _request(config_file),
            plan,
            cancellation=RecordingCancellation(),
        )
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
        logger.propagate = old_propagate

    messages = [(record.upgrade_module, record.getMessage()) for record in handler.records]
    assert ("firmware", "module 1/2: skipped, already at -") in messages
    assert any(
        module == "studio" and message.startswith("module 2/2: installing ")
        for module, message in messages
    )
    assert any(
        module == "studio" and message.startswith("module 2/2: installed in ")
        for module, message in messages
    )
    assert all(record.ip == IP for record in handler.records)


def test_runner_uses_injected_progress_reporter(tmp_path: Path, config_file: Path) -> None:
    """进度日志通过构造注入的 reporter 输出，不再依赖全局 logger。"""
    reporter = RecordingProgressReporter()
    runner = DeviceUpgradeRunner(_upgraders([]), reporter=reporter)

    runner.run(
        SimpleNamespace(ip=IP),  # type: ignore[arg-type]
        _request(config_file),
        _plan(tmp_path, ready=(UpgradeItemType.STUDIO,)),
        cancellation=RecordingCancellation(),
    )

    assert any(
        record.ip == IP and record.module == "studio" and "module 1/1: installing" in record.message
        for record in reporter.records
    )
    assert any(
        record.module == "studio" and "installed in" in record.message
        for record in reporter.records
    )
    # 事件字段比英文散文稳定：测试直接断言 stage/item/index/total。
    start = next(event for event in reporter.events if event.name == "module.start")
    assert (start.item, start.index, start.total) == ("studio", 1, 1)
    finished = next(event for event in reporter.events if event.name == "module.installed")
    assert (finished.item, finished.index, finished.total) == ("studio", 1, 1)
    assert finished.duration_s is not None


def test_runner_logs_device_output_tail(tmp_path: Path, config_file: Path) -> None:
    """安装器返回的输出尾部要进入日志，成功和失败都不能丢。"""
    from xarm_upgrader.infrastructure.logging import get_logger

    logger = get_logger()
    handler = _CollectingHandler()
    old_level = logger.level
    old_propagate = logger.propagate
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        calls: list[UpgradeItemType] = []
        runner = DeviceUpgradeRunner(
            _upgraders(calls, output_tail=("ALL_SUCCEED_FLAG:T", "Programming"))
        )
        runner.run(
            SimpleNamespace(ip=IP),  # type: ignore[arg-type]
            _request(config_file),
            _plan(tmp_path, ready=(UpgradeItemType.FIRMWARE,)),
            cancellation=RecordingCancellation(),
        )
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
        logger.propagate = old_propagate

    messages = [(record.upgrade_module, record.getMessage()) for record in handler.records]
    assert ("firmware", "device output (last 2 non-empty line(s)):") in messages
    assert ("firmware", "  | ALL_SUCCEED_FLAG:T") in messages
    assert ("firmware", "  | Programming") in messages


def test_runner_logs_install_report_steps(tmp_path: Path, config_file: Path) -> None:
    """InstallReport.steps 过去完全不进日志；现在逐条记录名称/退出码/结果。"""
    from xarm_upgrader.infrastructure.logging import get_logger

    logger = get_logger()
    handler = _CollectingHandler()
    old_level = logger.level
    old_propagate = logger.propagate
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        calls: list[UpgradeItemType] = []
        steps = (
            InstallStep(name="upload_package", exit_status=0, message="firmware.bin"),
            InstallStep(name="run_install", exit_status=1, succeeded=False, message="boom"),
        )
        runner = DeviceUpgradeRunner(_upgraders(calls, steps=steps))
        runner.run(
            SimpleNamespace(ip=IP),  # type: ignore[arg-type]
            _request(config_file),
            _plan(tmp_path, ready=(UpgradeItemType.FIRMWARE,)),
            cancellation=RecordingCancellation(),
        )
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
        logger.propagate = old_propagate

    messages = [(record.upgrade_module, record.getMessage()) for record in handler.records]
    assert ("firmware", "step upload_package: exit=0 ok: firmware.bin") in messages
    assert ("firmware", "step run_install: exit=1 FAILED: boom") in messages
