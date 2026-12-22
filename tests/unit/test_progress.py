"""``ProgressReporter`` 端口与适配器的测试。"""

from __future__ import annotations

from typing import Any

from xarm_upgrader.infrastructure.logging import (
    LoggingProgressLogger,
    LoggingProgressReporter,
)
from xarm_upgrader.progress import (
    DEFAULT_PROGRESS_REPORTER,
    NULL_PROGRESS_REPORTER,
    NullProgressLogger,
    ProgressEvent,
    TextProgressRenderer,
    render_progress_event,
)


def test_null_reporter_accepts_every_level() -> None:
    """静默实现必须接受全部级别、事件与格式化参数，调用方不需要特判。"""
    logger = NULL_PROGRESS_REPORTER.for_device("192.168.1.76", "firmware")

    logger.emit(ProgressEvent(name="module.start", item="firmware", index=1, total=6))
    logger.debug("debug %s", 1)
    logger.info("info")
    logger.warning("warning %d", 2)
    logger.error("error")

    assert isinstance(logger, NullProgressLogger)


def test_text_renderer_formats_module_failure_from_fields() -> None:
    """文本只由 renderer 生成；调用点只提供字段。"""
    event = ProgressEvent(
        name="module.failed",
        level="warning",
        item="pwr",
        index=3,
        total=6,
        duration_s=12.44,
        error_code="FLASH_PROTOCOL_FAILED",
        target_version="5.6.11",
    )

    assert TextProgressRenderer().render(event) == (
        "module 3/6: failed in 12.4s [FLASH_PROTOCOL_FAILED] (target 5.6.11)"
    )


def test_text_renderer_formats_device_failure_with_failed_modules() -> None:
    event = ProgressEvent(
        name="device.finish",
        level="error",
        index=1,
        total=1,
        state="FAILED",
        duration_s=180.34,
        error_code="FLASH_PROTOCOL_FAILED",
        detail="ALL_SUCCEED_FLAG:F reported",
        fields=(("failed_modules", "servo, end_io"),),
    )

    assert TextProgressRenderer().render(event) == (
        "device 1/1: FAILED [FLASH_PROTOCOL_FAILED] (180.3s): "
        "servo, end_io: ALL_SUCCEED_FLAG:F reported"
    )


def test_text_renderer_formats_lock_release_failure() -> None:
    event = ProgressEvent(
        name="lock.release_failed",
        level="warning",
        stage="lock",
        detail="releasing the device lock before reboot failed: rm failed",
    )

    assert TextProgressRenderer().render(event) == (
        "lock: releasing the device lock before reboot failed: rm failed"
    )


def test_text_renderer_falls_back_to_generic_fields() -> None:
    event = ProgressEvent(name="custom.event", stage="x", detail="hello")

    assert render_progress_event(event) == "custom.event stage=x hello"


def test_reboot_skipped_event_is_rendered() -> None:
    event = ProgressEvent(
        name="reboot.skipped",
        stage="reboot",
        detail="controller reboot skipped by request",
    )

    assert render_progress_event(event) == (
        "reboot skipped: controller reboot skipped by request"
    )


def test_logging_reporter_renders_events_before_writing(monkeypatch) -> None:
    """生产适配器先渲染事件，再按 level 写入对应方法。"""
    calls: list[tuple[str, str]] = []

    class _Adapter:
        def debug(self, message: str, *args: object) -> None:
            calls.append(("debug", message))

        def info(self, message: str, *args: object) -> None:
            calls.append(("info", message))

        def warning(self, message: str, *args: object) -> None:
            calls.append(("warning", message))

        def error(self, message: str, *args: object) -> None:
            calls.append(("error", message))

    monkeypatch.setattr(
        "xarm_upgrader.infrastructure.logging.progress_logger",
        lambda ip, upgrade_module="-": _Adapter(),
    )

    LoggingProgressReporter().for_device("192.168.1.76", "reboot").emit(
        ProgressEvent(
            name="reboot.failed",
            level="warning",
            stage="reboot",
            duration_s=180.0,
            detail="device did not become reachable",
        )
    )

    assert calls == [
        (
            "warning",
            "reboot: the controller did not become ready after 180.0s: "
            "device did not become reachable",
        )
    ]


def test_default_reporter_delegates_to_the_infrastructure_logger(
    monkeypatch,
) -> None:
    """默认实现保持原有输出：补 IP/模块并原样传递消息与参数。"""
    calls: list[tuple[Any, ...]] = []

    class _Adapter:
        def debug(self, message: str, *args: object) -> None:
            calls.append(("debug", message, args))

        def info(self, message: str, *args: object) -> None:
            calls.append(("info", message, args))

        def warning(self, message: str, *args: object) -> None:
            calls.append(("warning", message, args))

        def error(self, message: str, *args: object) -> None:
            calls.append(("error", message, args))

    def _fake_progress_logger(ip: str, upgrade_module: str = "-") -> _Adapter:
        calls.append(("device", ip, upgrade_module))
        return _Adapter()

    monkeypatch.setattr(
        "xarm_upgrader.infrastructure.logging.progress_logger",
        _fake_progress_logger,
    )

    DEFAULT_PROGRESS_REPORTER.for_device("192.168.1.76", "servo").info("board %d", 4)

    assert calls == [
        ("device", "192.168.1.76", "servo"),
        ("info", "board %d", (4,)),
    ]


def test_default_reporter_uses_the_single_infrastructure_adapter() -> None:
    """默认 reporter 复用基础设施适配器，Application 不再维护第二份实现。"""
    logger = DEFAULT_PROGRESS_REPORTER.for_device("192.168.1.76", "servo")

    assert isinstance(logger, LoggingProgressLogger)


def test_logging_reporter_adapts_the_device_logger(monkeypatch) -> None:
    """生产适配器只做协议转接，不改变级别或格式。"""
    calls: list[tuple[Any, ...]] = []

    class _Adapter:
        def debug(self, message: str, *args: object) -> None:
            calls.append(("debug", message, args))

        def info(self, message: str, *args: object) -> None:
            calls.append(("info", message, args))

        def warning(self, message: str, *args: object) -> None:
            calls.append(("warning", message, args))

        def error(self, message: str, *args: object) -> None:
            calls.append(("error", message, args))

    monkeypatch.setattr(
        "xarm_upgrader.infrastructure.logging.progress_logger",
        lambda ip, upgrade_module="-": _Adapter(),
    )

    logger = LoggingProgressReporter().for_device("192.168.1.76", "reboot")
    logger.warning("reconnect failed after %.1fs", 3.0)

    assert calls == [("warning", "reconnect failed after %.1fs", (3.0,))]
