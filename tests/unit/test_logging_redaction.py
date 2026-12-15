"""Log redaction, context formatting, and file logging tests."""

from __future__ import annotations

import logging
from pathlib import Path

from xarm_upgrader.infrastructure.logging import (
    BATCH_LOG_PREFIX,
    LOG_FORMAT,
    SUMMARY_LOG_SUFFIX,
    RedactingFilter,
    build_formatter,
    device_log_path,
    get_logger,
    logging_run,
    progress_logger,
    redact_mapping,
    redact_text,
)
from xarm_upgrader.progress import ProgressEvent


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


def _get_summary_logs(log_dir: Path) -> list[Path]:
    return sorted(log_dir.glob(f"{BATCH_LOG_PREFIX}*{SUMMARY_LOG_SUFFIX}"))


def test_logging_run_redacts_file_output(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    with logging_run(log_dir, console=False) as run:
        run.reporter.for_device("192.168.1.10", "studio").info("ssh password=%s", "hunter2")
        for handler in run.logger.handlers:
            handler.flush()
        assert run.logger is get_logger()
        summary_path = run.summary_path
    summary_text = summary_path.read_text(encoding="utf-8")
    assert "hunter2" not in summary_text
    assert "password=***" not in summary_text
    detail_file = device_log_path(log_dir, "192.168.1.10")
    assert detail_file.exists()
    detail_text = detail_file.read_text(encoding="utf-8")
    assert "hunter2" not in detail_text
    assert "password=***" in detail_text
    assert "[192.168.1.10] [studio]" in detail_text
    assert "[192.168.1.10] [studio]" not in summary_text
    assert LOG_FORMAT.startswith("[")


def test_logging_run_creates_batch_summary_and_per_ip_detail_logs(tmp_path: Path) -> None:
    """批次级与设备最终结果进入汇总日志，逐模块进度进入对应 IP 明细日志。"""
    log_dir = tmp_path / "logs"
    with logging_run(log_dir, console=False) as run:
        batch_log = run.reporter.for_device("-")
        batch_log.emit(
            ProgressEvent(
                name="batch.start",
                fields=(("devices", "2"), ("config", "upgrade_config.ini")),
            )
        )
        first = run.reporter.for_device("192.168.1.10")
        first.emit(ProgressEvent(name="device.start", index=1, total=2))
        first.emit(
            ProgressEvent(
                name="module.start",
                index=1,
                total=6,
                item="firmware",
                current_version="2.8.1",
                target_version="2.8.2",
            )
        )
        second = run.reporter.for_device("192.168.1.11")
        second.emit(ProgressEvent(name="device.start", index=2, total=2))
        first.emit(
            ProgressEvent(
                name="plan",
                stage="plan",
                detail="firmware:2.8.1->2.8.2",
                fields=(("requires_reboot", "True"),),
            )
        )
        first.emit(
            ProgressEvent(
                name="device.finish",
                index=1,
                total=2,
                state="SUCCESS",
                duration_s=12.5,
            )
        )
        second.emit(
            ProgressEvent(
                name="device.finish",
                level="error",
                index=2,
                total=2,
                state="FAILED",
                duration_s=3.0,
                error_code="DEVICE_NOT_DISABLED",
                detail="joint motors are enabled",
            )
        )
        batch_log.emit(
            ProgressEvent(
                name="batch.finish",
                duration_s=15.5,
                fields=(
                    ("succeeded", "1"),
                    ("total", "2"),
                    ("cancelled", "False"),
                ),
            )
        )
        for handler in run.logger.handlers:
            handler.flush()
        summary_path = run.summary_path

    summary_logs = _get_summary_logs(log_dir)
    assert summary_logs == [summary_path]
    summary_text = summary_path.read_text(encoding="utf-8")
    assert "batch start: 2 device(s)" in summary_text
    assert "plan: firmware:2.8.1->2.8.2" in summary_text
    assert "device 1/2: SUCCESS (12.5s)" in summary_text
    assert "device 2/2: FAILED [DEVICE_NOT_DISABLED]" in summary_text
    assert "batch finished: 1/2 device(s) succeeded" in summary_text
    # 逐设备过程明细只进对应 IP 的文件，不污染汇总日志。
    assert "connecting and building the plan" not in summary_text
    assert "module 1/6: installing" not in summary_text

    first_text = device_log_path(log_dir, "192.168.1.10").read_text(encoding="utf-8")
    second_text = device_log_path(log_dir, "192.168.1.11").read_text(encoding="utf-8")
    assert "connecting and building the plan" in first_text
    assert "module 1/6: installing 2.8.1 -> 2.8.2" in first_text
    assert "device 1/2: SUCCESS (12.5s)" in first_text
    assert "192.168.1.11" not in first_text
    assert "connecting and building the plan" in second_text
    assert "device 2/2: FAILED [DEVICE_NOT_DISABLED]" in second_text
    assert "joint motors are enabled" in second_text
    assert "192.168.1.10" not in second_text


def test_logging_run_generates_unique_summary_file_per_batch(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    with logging_run(log_dir, console=False) as first:
        first_path = first.summary_path
    with logging_run(log_dir, console=False) as second:
        second_path = second.summary_path
    assert first_path != second_path
    assert len(_get_summary_logs(log_dir)) == 2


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
