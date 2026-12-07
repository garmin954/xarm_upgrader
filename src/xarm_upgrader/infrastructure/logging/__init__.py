"""Logging configuration with redaction and device context."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from xarm_upgrader.domain.exceptions import ResourceValidationError
from xarm_upgrader.infrastructure.logging.context import (
    DeviceLoggerAdapter,
    LogContextFilter,
    device_logger,
)
from xarm_upgrader.infrastructure.logging.redaction import (
    RedactingFilter,
    RedactingFormatter,
    redact_mapping,
    redact_text,
)

LOGGER_NAME = "xarm_upgrader"
LOG_FILENAME = "upgrade.log"
LOG_FORMAT = "[%(asctime)s] [%(levelname)s] [%(ip)s] [%(upgrade_module)s] %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def build_formatter() -> logging.Formatter:
    """Return the documented, redacting log-line formatter."""
    return RedactingFormatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT)


def get_logger() -> logging.Logger:
    """Return the package logger without configuring handlers."""
    return logging.getLogger(LOGGER_NAME)


def progress_logger(ip: str, upgrade_module: str = "-") -> DeviceLoggerAdapter:
    """返回带 IP/模块上下文的进度日志适配器。

    控制台与文件 handler 的级别由 ``configure_logging()`` 统一决定；本函数
    只补上下文，不做任何 handler 配置，便于 Application/Upgrade 层在任意
    步骤输出同格式的进度行。
    """
    return device_logger(get_logger(), ip=ip, upgrade_module=upgrade_module)


def configure_logging(
    log_dir: Path,
    *,
    level: int = logging.INFO,
    console: bool = True,
) -> logging.Logger:
    """Configure the package logger with rotating file and console handlers.

    Safe to call repeatedly in tests: previous handlers on the package logger
    are closed and replaced. The root logger is never modified.
    """
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_dir / LOG_FILENAME,
            maxBytes=10 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
    except OSError as exc:
        raise ResourceValidationError(
            f"cannot initialise log directory {log_dir}: {exc}",
            stage="logging",
            cause=exc,
        ) from exc

    formatter = build_formatter()
    handlers: list[logging.Handler] = [file_handler]
    if console:
        handlers.append(logging.StreamHandler(stream=sys.stderr))
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(RedactingFilter())
        handler.addFilter(LogContextFilter())

    logger = get_logger()
    for old_handler in tuple(logger.handlers):
        logger.removeHandler(old_handler)
        old_handler.close()
    for handler in handlers:
        logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    # Paramiko 在连接失败时会用 logger.exception 把整段 traceback 打到
    # stderr；本工具已在 Application 层输出带 stage 的结构化错误，这里压低
    # paramiko 的日志，避免控制台被重复 traceback 淹没。
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
    logger.info(
        "logging configured: console=%s file=%s",
        console,
        log_dir / LOG_FILENAME,
    )
    return logger


__all__ = [
    "LOGGER_NAME",
    "LOG_FILENAME",
    "DeviceLoggerAdapter",
    "LogContextFilter",
    "RedactingFilter",
    "RedactingFormatter",
    "build_formatter",
    "configure_logging",
    "device_logger",
    "get_logger",
    "progress_logger",
    "redact_mapping",
    "redact_text",
]
