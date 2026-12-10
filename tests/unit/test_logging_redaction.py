"""Log redaction, context formatting, and file logging tests."""

from __future__ import annotations

import logging
from pathlib import Path

from xarm_upgrader.infrastructure.logging import (
    LOG_FILENAME,
    LOG_FORMAT,
    RedactingFilter,
    build_formatter,
    get_logger,
    logging_run,
    progress_logger,
    redact_mapping,
    redact_text,
)


def test_redact_common_credential_forms() -> None:
    assert redact_text("password=hunter2") == "password=***"
    assert redact_text("token: 'abc123'") == "token: ***"
    assert redact_text("--password hunter2") == "--password ***"
    assert redact_text("Authorization: Bearer abc.def") == "Authorization: Bearer ***"
    assert (
        redact_text("https://user:secret@example.com/path") == "https://user:***@example.com/path"
    )
    assert redact_text("echo 'p@ss' | sudo -S true") == "echo '***' | sudo -S true"
    key = "-----BEGIN RSA PRIVATE KEY-----\nMII\n-----END RSA PRIVATE KEY-----"
    assert redact_text(key) == "[REDACTED PRIVATE KEY]"


def test_non_secret_text_is_unchanged() -> None:
    text = "password policy says tokens must be rotated"
    assert redact_text(text) == text


def test_filter_redacts_args_without_corrupting_placeholders() -> None:
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="password=%s",
        args=("hunter2",),
        exc_info=None,
    )
    assert RedactingFilter().filter(record)
    assert record.getMessage() == "password=***"
    assert "hunter2" not in record.getMessage()


def test_formatter_includes_ip_and_module() -> None:
    logger = logging.getLogger("xarm_upgrader.test")
    record = logger.makeRecord(
        "xarm_upgrader.test",
        logging.INFO,
        __file__,
        1,
        "installed",
        (),
        None,
        extra={"ip": "192.168.1.10", "upgrade_module": "servo"},
    )
    RedactingFilter().filter(record)
    formatted = build_formatter().format(record)
    assert "[192.168.1.10] [servo] installed" in formatted


def test_redact_mapping() -> None:
    assert redact_mapping({"password": "hunter2", "note": "ok"}) == {
        "password": "***",
        "note": "ok",
    }


def test_progress_logger_adds_ip_and_module_context() -> None:
    """进度日志必须带上 IP 与模块，控制台才能区分是哪台设备/哪一步。"""
    logger = get_logger()
    records: list[logging.LogRecord] = []

    class _Handler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    handler = _Handler()
    old_level = logger.level
    old_propagate = logger.propagate
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        progress_logger("192.168.1.76", "servo").info("flashing board %d", 1)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)
        logger.propagate = old_propagate

    assert len(records) == 1
    record = records[0]
    assert record.ip == "192.168.1.76"
    assert record.upgrade_module == "servo"
    formatted = build_formatter().format(record)
    assert "[192.168.1.76] [servo] flashing board 1" in formatted


def test_logging_run_silences_paramiko_tracebacks(tmp_path: Path) -> None:
    """连接失败的结构化错误由本工具输出，paramiko 不再重复打印 traceback。"""
    paramiko = logging.getLogger("paramiko")
    previous_level = paramiko.level

    with logging_run(tmp_path / "logs", console=False):
        assert paramiko.level == logging.CRITICAL

    assert paramiko.level == previous_level


def test_logging_run_redacts_file_output(tmp_path: Path) -> None:
    with logging_run(tmp_path / "logs", console=False) as run:
        run.reporter.for_device("192.168.1.10", "studio").info("ssh password=%s", "hunter2")
        for handler in run.logger.handlers:
            handler.flush()
        assert run.logger is get_logger()
    log_file = tmp_path / "logs" / LOG_FILENAME
    text = log_file.read_text(encoding="utf-8")
    assert "hunter2" not in text
    assert "password=***" in text
    assert "[192.168.1.10] [studio]" in text
    assert LOG_FORMAT.startswith("[")


def test_logging_run_owns_only_its_handlers_and_restores_level(tmp_path: Path) -> None:
    """句柄不替换别人的 handler，也不修改 propagate；关闭时恢复级别。"""
    logger = get_logger()
    existing = logging.NullHandler()
    logger.addHandler(existing)
    previous_level = logger.level
    previous_propagate = logger.propagate
    try:
        run = logging_run(tmp_path / "logs", console=False)
        added = tuple(handler for handler in logger.handlers if handler is not existing)
        assert added
        run.close()
        assert existing in logger.handlers
        assert logger.level == previous_level
        assert logger.propagate == previous_propagate
        assert all(handler not in logger.handlers for handler in added)
        run.close()  # 幂等
    finally:
        logger.removeHandler(existing)
