"""``XarmUpgrader`` 门面类单元测试；不连接真实设备。"""

from __future__ import annotations

import inspect
import logging
from pathlib import Path
from typing import Any

import pytest

from tests.support import BASE_CONFIG, FIRMWARE_PACKAGE, write_firmware_package
from xarm_upgrader import XarmUpgrader
from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.config.loader import load_config_text
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.exceptions import (
    ConfigurationError,
    DeviceReadError,
    ResourceValidationError,
)
from xarm_upgrader.domain.exceptions import ConnectionError as DeviceConnectionError
from xarm_upgrader.domain.models.device import (
    AxisVersion,
    ControllerStatus,
    DeviceInfo,
    DeviceVersions,
    VersionReadResult,
)
from xarm_upgrader.domain.models.lock import LockEvaluation, LockRecord, LockState
from xarm_upgrader.domain.models.results import BatchResult
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.infrastructure.logging import (
    BATCH_LOG_PREFIX,
    SUMMARY_LOG_SUFFIX,
    device_log_path,
    get_logger,
)
from xarm_upgrader.operations import build_xarm_upgrader


class RecordingReporter:
    def __init__(self) -> None:
        self.devices: list[tuple[str, str]] = []
        self.events: list[Any] = []

    def for_device(self, ip: str, upgrade_module: str = "-") -> Any:
        self.devices.append((ip, upgrade_module))
        return self

    def emit(self, event: Any) -> None:
        self.events.append(event)


class ListHandler(logging.Handler):
    """收集日志记录，用于验证 Logger 类型日志源确实收到进度事件。"""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


class BlockingFactory:
    """记录打开请求并立即拒绝连接，用于验证目标选择与取消令牌。"""

    def __init__(self) -> None:
        self.opened: list[str] = []
        self.configs: list[AppConfig] = []

    def open(self, ip: str, *, config: AppConfig) -> Any:
        self.opened.append(ip)
        self.configs.append(config)
        raise DeviceConnectionError("connection blocked by test", stage="test")


class FakeCo0Output:
    """记录 CO0 置高/恢复调用。"""

    def __init__(self, calls: list[str]) -> None:
        self._calls = calls

    def set_high(self) -> None:
        self._calls.append("co0.set_high")

    def reopen(self) -> None:
        self._calls.append("co0.reopen")

    def restore(self) -> None:
        self._calls.append("co0.restore")


class FakeSession:
    """满足预检、重启、解锁与版本读取所需窄协议的测试会话。"""

    def __init__(
        self,
        ip: str,
        *,
        lock_state: LockState = LockState.ABSENT,
        lock_record: LockRecord | None = None,
        read_outcomes: list[VersionReadResult | BaseException] | None = None,
    ) -> None:
        self.ip = ip
        self.closed = False
        self.rebooted = False
        self.lock_acquired = False
        self.removed_locks: list[LockRecord] = []
        self.read_status_calls = 0
        self.read_motor_calls = 0
        self.output_calls: list[str] = []
        self._lock_state = lock_state
        self._lock_record = lock_record
        self._read_outcomes = list(read_outcomes) if read_outcomes is not None else None

    @property
    def verification_output(self) -> Any | None:
        return FakeCo0Output(self.output_calls)

    def connect(self, timeout_s: float) -> None:
        del timeout_s

    def close(self) -> None:
        self.closed = True

    def read_architecture(self) -> Architecture:
        return Architecture.AARCH64

    def read_identity(self) -> DeviceInfo:
        return DeviceInfo(
            ip=self.ip,
            arm_sn="XS130510D43A04",
            arm_model=ArmModel.XS1305,
            controller_sn="DG100022050L01",
            controller_model=ControllerModel.DG1000,
            architecture=Architecture.AARCH64,
            axis_count=7,
            device_type=7,
        )

    def read_versions(self) -> DeviceVersions:
        return _versions()

    def read_all_versions(self, *, include_studio: bool = True) -> VersionReadResult:
        del include_studio
        if self._read_outcomes:
            outcome = self._read_outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        return VersionReadResult(versions=_versions())

    def read_studio_version(self) -> Version:
        return Version.parse("2.8.2")

    def read_controller_status(self) -> ControllerStatus:
        self.read_status_calls += 1
        return ControllerStatus(state=4, mode=1, error_code=0, warn_code=0)

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        self.read_motor_calls += 1
        return (True,) * 7

    def acquire_upgrade_lock(self) -> None:
        self.lock_acquired = True

    def reboot(self) -> None:
        self.rebooted = True

    def wait_until_ready(self, timeout_s: float) -> bool:
        del timeout_s
        return True

    def inspect_upgrade_lock(self) -> LockEvaluation:
        return LockEvaluation(state=self._lock_state, record=self._lock_record)

    def remove_stale_upgrade_lock(self, expected: LockRecord) -> None:
        self.removed_locks.append(expected)


class FakeFactory:
    def __init__(
        self,
        *,
        lock_state: LockState = LockState.ABSENT,
        lock_record: LockRecord | None = None,
        read_outcomes: list[VersionReadResult | BaseException] | None = None,
    ) -> None:
        self.opened: list[str] = []
        self.configs: list[AppConfig] = []
        self.sessions: list[FakeSession] = []
        self._lock_state = lock_state
        self._lock_record = lock_record
        self._read_outcomes = read_outcomes

    def open(self, ip: str, *, config: AppConfig) -> FakeSession:
        self.opened.append(ip)
        self.configs.append(config)
        session = FakeSession(
            ip,
            lock_state=self._lock_state,
            lock_record=self._lock_record,
            read_outcomes=self._read_outcomes,
        )
        self.sessions.append(session)
        return session


def _versions() -> DeviceVersions:
    return DeviceVersions(
        firmware=Version.parse("2.8.2"),
        studio=Version.parse("2.8.2"),
        servo=tuple(
            AxisVersion(axis=axis, version=Version.parse("5.0.19")) for axis in range(1, 8)
        ),
        end_io=Version.parse("3.1.7"),
        safe=Version.parse("5.6.15"),
        pwr=Version.parse("5.6.11"),
    )


def test_constructor_normalizes_ips_and_add_ip_dedupes(app_config: AppConfig) -> None:
    upgrader = XarmUpgrader(
        ["192.168.1.76", " 192.168.1.76 ", "192.168.1.77"],
        app_config,
    )

    assert upgrader.ips == ("192.168.1.76", "192.168.1.77")
    upgrader.add_ip("192.168.1.77")
    upgrader.add_ip("192.168.1.78")
    assert upgrader.ips == ("192.168.1.76", "192.168.1.77", "192.168.1.78")
    with pytest.raises(ConfigurationError):
        upgrader.add_ip("not-an-ip")
    with pytest.raises(ConfigurationError):
        upgrader.add_ip(123)  # type: ignore[arg-type]


def test_constructor_loads_ip_file_when_ips_not_given(
    app_config: AppConfig,
    tmp_path: Path,
) -> None:
    ip_file = tmp_path / "targets.txt"
    ip_file.write_text("# targets\n192.168.1.80\n\n192.168.1.81\n", encoding="utf-8")

    upgrader = XarmUpgrader(config=app_config, ip_file="targets.txt")

    assert upgrader.ips == ("192.168.1.80", "192.168.1.81")
    assert upgrader.ip_file == ip_file.resolve()


def test_explicit_ips_take_precedence_over_ip_file(app_config: AppConfig) -> None:
    upgrader = XarmUpgrader(
        "192.168.1.76",
        config=app_config,
        ip_file="missing.txt",
    )

    assert upgrader.ips == ("192.168.1.76",)
    assert upgrader.ip_file is not None


def test_no_targets_raises_until_add_ip(app_config: AppConfig) -> None:
    upgrader = XarmUpgrader(config=app_config)

    with pytest.raises(ConfigurationError):
        upgrader.reboot()

    upgrader.add_ip("192.168.1.76")
    assert upgrader.ips == ("192.168.1.76",)


def test_empty_ip_file_reports_the_file_path(app_config: AppConfig, tmp_path: Path) -> None:
    ip_file = tmp_path / "empty.txt"
    ip_file.write_text("# no addresses\n", encoding="utf-8")
    upgrader = XarmUpgrader(config=app_config, ip_file=ip_file)

    with pytest.raises(ConfigurationError, match="no target IP addresses were found"):
        upgrader.reboot()


def test_invalid_ip_fails_before_any_batch(
    app_config: AppConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[object] = []
    monkeypatch.setattr(
        "xarm_upgrader.upgrader.build_batch_manager",
        lambda *args, **kwargs: called.append((args, kwargs)),
    )

    with pytest.raises(ConfigurationError):
        XarmUpgrader(["not-an-ip"], config=app_config)

    assert called == []


def test_corrupt_package_blocks_run_before_batch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """坏包必须在本地预检阻断，不能先创建批次或连接设备。"""
    package = tmp_path / FIRMWARE_PACKAGE
    write_firmware_package(package)
    package.write_bytes(package.read_bytes()[:128])
    config_path = tmp_path / "upgrade_config.ini"
    config_path.write_text(BASE_CONFIG, encoding="utf-8")
    called: list[object] = []
    monkeypatch.setattr(
        "xarm_upgrader.upgrader.build_batch_manager",
        lambda *args, **kwargs: called.append((args, kwargs)),
    )
    upgrader = XarmUpgrader("192.168.1.50", config=config_path)

    with pytest.raises(ResourceValidationError) as caught:
        upgrader.run()

    assert caught.value.code is ErrorCode.RESOURCE_INVALID
    assert called == []


def test_run_uses_stored_targets_overrides_and_cancellation(
    app_config: AppConfig,
    resource_tree: Path,
) -> None:
    del resource_tree
    factory = BlockingFactory()
    upgrader = build_xarm_upgrader(["192.168.1.76"], app_config, factory=factory)

    result = upgrader.run()

    assert isinstance(result, BatchResult)
    assert factory.opened == ["192.168.1.76"]
    assert factory.configs[0] is app_config

    token = CancellationToken()
    token.cancel("test cancellation")
    cancelled = upgrader.run(["192.168.1.77"], cancellation=token)

    assert cancelled.cancelled is True
    assert factory.opened == ["192.168.1.76"]


def test_run_forwards_skip_controller_reboot(
    app_config: AppConfig,
    resource_tree: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del resource_tree
    captured: list[Any] = []

    class FakeManager:
        def run(self, request: Any, *, cancellation: Any = None) -> BatchResult:
            del cancellation
            captured.append(request)
            return BatchResult(devices=())

    monkeypatch.setattr(
        "xarm_upgrader.upgrader.build_batch_manager",
        lambda *args, **kwargs: FakeManager(),
    )
    upgrader = XarmUpgrader("192.168.1.76", config=app_config)

    upgrader.run(skip_controller_reboot=True)

    assert len(captured) == 1
    assert captured[0].skip_controller_reboot is True


def test_reboot_target_selection(app_config: AppConfig) -> None:
    factory = FakeFactory()
    upgrader = build_xarm_upgrader(
        ["192.168.1.76", "192.168.1.77"],
        app_config,
        factory=factory,
    )

    first = upgrader.reboot()
    second = upgrader.reboot("192.168.1.78")
    third = upgrader.reboot(["192.168.1.78", "192.168.1.79"])
    fourth = upgrader.reboot([])

    assert factory.opened == [
        "192.168.1.76",
        "192.168.1.77",
        "192.168.1.78",
        "192.168.1.78",
        "192.168.1.79",
        "192.168.1.76",
        "192.168.1.77",
    ]
    assert all(result.succeeded for result in (first, second, third, fourth))
    assert factory.configs[0] is app_config
    assert upgrader.ips == ("192.168.1.76", "192.168.1.77")

    opened_before_cancel = list(factory.opened)
    token = CancellationToken()
    token.cancel("test cancellation")
    cancelled = upgrader.reboot(cancellation=token)

    assert cancelled.cancelled is True
    assert factory.opened == opened_before_cancel


def test_unlock_target_selection_and_confirm(app_config: AppConfig) -> None:
    record = LockRecord(
        pid=15336,
        started_at="2026-12-14T07:39:42+00:00",
        client_id="client",
        task_id="old-task",
    )
    factory = FakeFactory(lock_state=LockState.STALE, lock_record=record)
    upgrader = build_xarm_upgrader(
        ["192.168.1.76", "192.168.1.77"],
        app_config,
        factory=factory,
    )

    unconfirmed = upgrader.unlock()

    assert factory.opened == ["192.168.1.76", "192.168.1.77"]
    assert all(not device.removed for device in unconfirmed.devices)
    assert all(session.removed_locks == [] for session in factory.sessions)

    confirm = lambda _record: True  # noqa: E731
    confirmed = upgrader.unlock("192.168.1.78", confirm=confirm)

    assert factory.opened[-1] == "192.168.1.78"
    assert confirmed.devices[0].removed is True
    assert factory.sessions[-1].removed_locks == [record]


def test_get_current_versions_target_selection(app_config: AppConfig) -> None:
    factory = FakeFactory()
    upgrader = build_xarm_upgrader(
        ["192.168.1.76", "192.168.1.77"],
        app_config,
        factory=factory,
    )

    result = upgrader.get_current_versions()

    assert factory.opened == ["192.168.1.76", "192.168.1.77"]
    assert result.succeeded is True

    override = upgrader.get_current_versions("192.168.1.78")

    assert factory.opened[-1] == "192.168.1.78"
    assert override.succeeded is True


def test_get_current_versions_requires_opt_in_for_temporary_enable(
    app_config: AppConfig,
) -> None:
    error = DeviceReadError("versions unavailable", stage="versions")
    factory = FakeFactory(read_outcomes=[error])
    upgrader = build_xarm_upgrader(["192.168.1.76"], app_config, factory=factory)

    result = upgrader.get_current_versions()

    device = result.devices[0]
    assert device.error_code is ErrorCode.DEVICE_READ_FAILED
    assert "allow_temporary_co0_high=True" in (device.message or "")
    assert factory.sessions[0].read_status_calls == 0
    assert factory.sessions[0].output_calls == []


def test_get_current_versions_uses_co0_assist_only_after_read_failure(
    app_config: AppConfig,
) -> None:
    error = DeviceReadError("versions unavailable", stage="versions")
    success = VersionReadResult(versions=_versions())
    factory = FakeFactory(read_outcomes=[error, success])
    upgrader = build_xarm_upgrader(["192.168.1.76"], app_config, factory=factory)

    result = upgrader.get_current_versions(allow_temporary_co0_high=True)

    assert result.succeeded is True
    assert result.devices[0].versions == _versions()
    assert result.devices[0].temporary_enable_used is True
    session = factory.sessions[0]
    assert session.output_calls == ["co0.set_high", "co0.restore"]
    assert session.read_status_calls == 0
    assert session.read_motor_calls == 0
    assert session.lock_acquired is True


def test_custom_reporter_is_passed_through(
    app_config: AppConfig,
    resource_tree: Path,
) -> None:
    del resource_tree
    reporter = RecordingReporter()
    upgrader = build_xarm_upgrader(
        ["192.168.1.76"],
        app_config,
        log=reporter,
        factory=BlockingFactory(),
    )

    upgrader.run()

    assert ("192.168.1.76", "-") in reporter.devices
    assert reporter.events


def test_host_logger_receives_progress(
    app_config: AppConfig,
    resource_tree: Path,
) -> None:
    del resource_tree
    records: list[logging.LogRecord] = []

    class Handler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    host_logger = logging.getLogger("host.xarm")
    handler = Handler()
    host_logger.addHandler(handler)
    previous_level = host_logger.level
    host_logger.setLevel(logging.INFO)
    try:
        upgrader = build_xarm_upgrader(
            ["192.168.1.76"],
            app_config,
            log=host_logger,
            factory=BlockingFactory(),
        )
        upgrader.run()
    finally:
        host_logger.removeHandler(handler)
        host_logger.setLevel(previous_level)

    assert records


def test_log_directory_creates_batch_and_device_logs_and_restores_handlers(
    app_config: AppConfig,
    resource_tree: Path,
    tmp_path: Path,
) -> None:
    del resource_tree
    logger = get_logger()
    before = tuple(logger.handlers)
    log_dir = tmp_path / "logs"
    upgrader = build_xarm_upgrader(
        ["192.168.1.76"],
        app_config,
        log_dir,
        factory=BlockingFactory(),
    )

    upgrader.run()

    summaries = list(log_dir.glob(f"{BATCH_LOG_PREFIX}*{SUMMARY_LOG_SUFFIX}"))
    assert len(summaries) == 1
    assert "device 1/1: FAILED" in summaries[0].read_text(encoding="utf-8")
    detail = device_log_path(log_dir, "192.168.1.76")
    assert detail.exists()
    assert "connecting and building the plan" in detail.read_text(encoding="utf-8")
    assert tuple(logger.handlers) == before


def test_none_log_uses_package_logger(
    app_config: AppConfig,
    resource_tree: Path,
) -> None:
    del resource_tree
    logger = get_logger()
    handler = ListHandler()
    previous_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        build_xarm_upgrader(
            ["192.168.1.76"],
            app_config,
            factory=BlockingFactory(),
        ).run()
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)

    assert handler.records


def test_config_methods_use_stored_ini_and_reload_config(
    config_file: Path,
) -> None:
    upgrader = XarmUpgrader(config=config_file)

    targets = upgrader.get_target_versions()
    assert targets["firmware"] == "2.8.2"
    items = upgrader.get_config_items()
    assert items["common"]["retry"] == "1"

    updated = upgrader.set_config_item("Versions", "firmware_xarm", "2.8.1")
    assert updated["Versions"]["firmware_xarm"] == "2.8.1"
    assert upgrader.get_target_versions()["firmware"] == "2.8.1"
    assert (
        upgrader.config.versions.targets[
            next(item for item in upgrader.config.versions.targets if item.value == "firmware")
        ].normalized
        == "2.8.1"
    )

    updated = upgrader.set_config_items(
        {"common": {"retry": "2"}, "Versions": {"firmware_xarm": "2.8.0"}}
    )
    assert updated["common"]["retry"] == "2"
    assert upgrader.get_config_items()["common"]["retry"] == "2"
    assert upgrader.get_target_versions()["firmware"] == "2.8.0"

    with pytest.raises(ConfigurationError):
        upgrader.set_config_item("common", "unknown_option", "1")
    assert "unknown_option" not in upgrader.get_config_items()["common"]
    assert "command_timeout_s" not in upgrader.get_config_items()["common"]


def test_inline_config_rejects_config_item_persistence(tmp_path: Path) -> None:
    config = load_config_text(BASE_CONFIG, source=tmp_path / "script.py", project_root=tmp_path)
    upgrader = XarmUpgrader(config=config)

    assert upgrader.get_target_versions()["firmware"] == "2.8.2"
    with pytest.raises(ConfigurationError, match="inline configuration"):
        upgrader.get_config_items()
    with pytest.raises(ConfigurationError, match="inline configuration"):
        upgrader.set_config_item("common", "retry", "2")


def test_default_config_path_is_upgrade_config_ini(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "upgrade_config.ini").write_text(BASE_CONFIG, encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    upgrader = XarmUpgrader()

    assert upgrader.get_target_versions()["pwr"] == "5.6.11"


def test_invalid_config_path_or_type_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        XarmUpgrader(config=tmp_path / "missing.ini")
    with pytest.raises(ConfigurationError):
        XarmUpgrader(config=object())  # type: ignore[arg-type]


def test_public_constructor_has_no_device_factory_seam(app_config: AppConfig) -> None:
    assert "factory" not in inspect.signature(XarmUpgrader).parameters
    with pytest.raises(TypeError):
        XarmUpgrader(config=app_config, factory=object())  # type: ignore[call-arg]


def test_invalid_log_type_raises(app_config: AppConfig) -> None:
    with pytest.raises(ConfigurationError):
        XarmUpgrader(config=app_config, log=object())  # type: ignore[arg-type]
    with pytest.raises(ConfigurationError):
        XarmUpgrader(config=app_config, log="   ")
