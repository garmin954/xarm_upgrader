"""输出生命周期 owner 单元测试：Logger、Reporter、目录与 None 适配。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from xarm_upgrader.domain.exceptions import ConfigurationError
from xarm_upgrader.infrastructure.logging import (
    BATCH_LOG_PREFIX,
    SUMMARY_LOG_SUFFIX,
    device_log_path,
    get_logger,
)
from xarm_upgrader.infrastructure.logging.run_output import RunOutput


class ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


class RecordingReporter:
    def __init__(self) -> None:
        self.ips: list[str] = []

    def for_device(self, ip: str, upgrade_module: str = "-") -> Any:
        del upgrade_module
        self.ips.append(ip)
        return self


def test_none_log_uses_package_logger(tmp_path: Path) -> None:
    logger = get_logger()
    handler = ListHandler()
    previous_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        with RunOutput(None, base_dir=tmp_path).open() as session:
            session.reporter.for_device("192.168.1.10").info("progress line")
            session.log_signal("ignored without file output")
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)

    assert any("progress line" in record.getMessage() for record in handler.records)


def test_host_logger_receives_progress(tmp_path: Path) -> None:
    logger = logging.getLogger("host.test.run_output")
    handler = ListHandler()
    previous_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        with RunOutput(logger, base_dir=tmp_path).open() as session:
            session.reporter.for_device("192.168.1.10").info("host progress")
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)

    assert any("host progress" in record.getMessage() for record in handler.records)


def test_custom_reporter_is_used_directly(tmp_path: Path) -> None:
    reporter = RecordingReporter()

    with RunOutput(reporter, base_dir=tmp_path).open() as session:
        assert session.reporter is reporter
        session.reporter.for_device("192.168.1.10")

    assert reporter.ips == ["192.168.1.10"]


def test_directory_log_owns_handlers_and_signal_sink(tmp_path: Path) -> None:
    logger = get_logger()
    before = tuple(logger.handlers)
    log_dir = tmp_path / "nested" / "logs"

    with RunOutput("nested/logs", base_dir=tmp_path).open() as session:
        summaries = list(log_dir.glob(f"{BATCH_LOG_PREFIX}*{SUMMARY_LOG_SUFFIX}"))
        assert len(summaries) == 1
        session.reporter.for_device("192.168.1.10").info("device progress line")
        session.log_signal("cancellation requested")

    assert tuple(logger.handlers) == before
    text = summaries[0].read_text(encoding="utf-8")
    assert "[Ctrl+C] cancellation requested" in text
    assert "device progress line" not in text
    detail = device_log_path(log_dir, "192.168.1.10").read_text(encoding="utf-8")
    assert "device progress line" in detail


def test_invalid_log_sources_raise(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        RunOutput(object(), base_dir=tmp_path)  # type: ignore[arg-type]
    with pytest.raises(ConfigurationError):
        RunOutput("   ", base_dir=tmp_path)
