"""Log redaction, context formatting, and file logging tests."""

from __future__ import annotations

import logging
from pathlib import Path

from xarm_upgrader.infrastructure.logging import (
    LOG_FILENAME,
    LOG_FORMAT,
    RedactingFilter,
    build_formatter,
    configure_logging,
    device_logger,
    get_logger,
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


def test_configure_logging_redacts_file_output(tmp_path: Path) -> None:
    logger = configure_logging(tmp_path / "logs", console=False)
    adapter = device_logger(logger, ip="192.168.1.10", upgrade_module="studio")
    adapter.info("ssh password=%s", "hunter2")
    for handler in logger.handlers:
        handler.flush()
    log_file = tmp_path / "logs" / LOG_FILENAME
    text = log_file.read_text(encoding="utf-8")
    assert "hunter2" not in text
    assert "password=***" in text
    assert "[192.168.1.10] [studio]" in text
    assert LOG_FORMAT.startswith("[")
    assert logger is get_logger()
