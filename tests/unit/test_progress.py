"""``ProgressReporter`` 端口与适配器的测试。"""

from __future__ import annotations

from typing import Any

from xarm_upgrader.application.progress import (
    DEFAULT_PROGRESS_REPORTER,
    NULL_PROGRESS_REPORTER,
    NullProgressLogger,
)
from xarm_upgrader.infrastructure.logging import LoggingProgressReporter


def test_null_reporter_accepts_every_level() -> None:
    """静默实现必须接受全部级别与格式化参数，调用方不需要特判。"""
    logger = NULL_PROGRESS_REPORTER.for_device("192.168.1.76", "firmware")

    logger.debug("debug %s", 1)
    logger.info("info")
    logger.warning("warning %d", 2)
    logger.error("error")

    assert isinstance(logger, NullProgressLogger)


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
