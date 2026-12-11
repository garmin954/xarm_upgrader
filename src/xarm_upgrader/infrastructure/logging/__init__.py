"""Logging configuration with redaction and device context."""

from __future__ import annotations

import logging
import os
import sys
from contextlib import suppress
from datetime import datetime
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
from xarm_upgrader.progress import (
    ProgressEvent,
    ProgressLogger,
    ProgressRenderer,
    TextProgressRenderer,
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

    控制台与文件 handler 的级别由 ``logging_run()`` 统一决定；本函数
    只补上下文，不做任何 handler 配置，便于 Application/Upgrade 层在任意
    步骤输出同格式的进度行。
    """
    return device_logger(get_logger(), ip=ip, upgrade_module=upgrade_module)


class LoggingProgressLogger:
    """把 ``ProgressLogger`` 调用转交给设备上下文日志适配器。

    ``DeviceLoggerAdapter`` 负责补 IP/模块字段；``ProgressRenderer`` 负责把
    结构化事件渲染成文本。本类只做协议适配，不改变级别或脱敏规则。
    """

    __slots__ = ("_adapter", "_renderer")

    def __init__(
        self,
        adapter: DeviceLoggerAdapter,
        renderer: ProgressRenderer | None = None,
    ) -> None:
        self._adapter = adapter
        self._renderer = renderer or TextProgressRenderer()

    def emit(self, event: ProgressEvent) -> None:
        text = self._renderer.render(event)
        if event.level == "debug":
            self._adapter.debug(text)
        elif event.level == "warning":
            self._adapter.warning(text)
        elif event.level == "error":
            self._adapter.error(text)
        else:
            self._adapter.info(text)

    def debug(self, message: str, *args: object) -> None:
        self._adapter.debug(message, *args)

    def info(self, message: str, *args: object) -> None:
        self._adapter.info(message, *args)

    def warning(self, message: str, *args: object) -> None:
        self._adapter.warning(message, *args)

    def error(self, message: str, *args: object) -> None:
        self._adapter.error(message, *args)


class LoggingProgressReporter:
    """``ProgressReporter`` 的生产实现：写入一个已配置的 logger。

    ``logger`` 缺省为包 logger；``LoggingRun`` 会把同一次运行的 logger 传给
    本类，库调用方也可以传入自己的 logger。``renderer`` 缺省为文本
    renderer；将来需要 JSON 审计时，只需传入另一个 ``ProgressRenderer``。
    """

    __slots__ = ("_logger", "_renderer")

    def __init__(
        self,
        renderer: ProgressRenderer | None = None,
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        self._renderer = renderer
        self._logger = logger

    def for_device(self, ip: str, upgrade_module: str = "-") -> ProgressLogger:
        adapter = (
            progress_logger(ip, upgrade_module)
            if self._logger is None
            else device_logger(self._logger, ip=ip, upgrade_module=upgrade_module)
        )
        return LoggingProgressLogger(adapter, self._renderer)


class LoggingRun:
    """一次运行的日志生命周期句柄。

    句柄只拥有自己创建的 handler：``logging_run()`` 构造时附加，
    ``close()`` 时移除并关闭。它**不替换**其它 handler，也不修改
    ``propagate``；重复运行或库调用方自己的 handler 不会被覆盖。
    ``logger`` 与 ``reporter`` 指向同一个已配置的 logger。
    """

    __slots__ = (
        "_closed",
        "_handlers",
        "_log_path",
        "_logger",
        "_paramiko_level",
        "_previous_level",
        "_reporter",
    )

    def __init__(
        self,
        logger: logging.Logger,
        handlers: tuple[logging.Handler, ...],
        *,
        log_path: Path,
        previous_level: int,
        paramiko_level: int,
    ) -> None:
        self._logger = logger
        self._handlers = handlers
        self._log_path = log_path
        self._previous_level = previous_level
        self._paramiko_level = paramiko_level
        self._closed = False
        self._reporter = LoggingProgressReporter(logger=logger)

    @property
    def logger(self) -> logging.Logger:
        return self._logger

    @property
    def reporter(self) -> LoggingProgressReporter:
        return self._reporter

    def log_signal(self, message: str) -> None:
        """在信号处理器内把一条 WARNING 追加到日志文件。

        SIGINT 可能正好打断一次日志写入；若在处理器里走 ``logging``，会再次
        申请同一个 handler 锁而死锁。这里用独立的文件描述符追加，打开、
        写入、关闭都很短，不长期持有 fd，因此不会阻止日志轮转。
        处理器不能抛异常，所有文件错误都静默忽略。
        """
        line = (
            f"[{datetime.now().strftime(LOG_DATE_FORMAT)}] [WARNING] [-] [-] [Ctrl+C] {message}\n"
        )
        try:
            fd = os.open(self._log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        except OSError:
            return
        with suppress(OSError):
            try:
                os.write(fd, line.encode("utf-8", "replace"))
            finally:
                os.close(fd)

    def __enter__(self) -> LoggingRun:
        return self

    def __exit__(self, *exc_info: object) -> None:
        del exc_info
        self.close()

    def close(self) -> None:
        """移除并关闭本次运行的 handler，恢复 logger 级别；可重复调用。"""
        if self._closed:
            return
        self._closed = True
        for handler in self._handlers:
            self._logger.removeHandler(handler)
            handler.close()
        self._handlers = ()
        self._logger.setLevel(self._previous_level)
        logging.getLogger("paramiko").setLevel(self._paramiko_level)


def logging_run(
    log_dir: Path,
    *,
    level: int = logging.INFO,
    console: bool = True,
) -> LoggingRun:
    """为一次运行创建 handler 并返回可关闭的句柄。

    与旧的全局 ``configure_logging`` 不同：本函数不删除已有 handler，也不
    修改 ``propagate``。句柄关闭时只移除自己附加的 handler。日志目录初始化
    失败仍抛 ``ResourceValidationError``。
    """
    log_path = log_dir / LOG_FILENAME
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_path,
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
    paramiko_logger = logging.getLogger("paramiko")
    run = LoggingRun(
        logger,
        tuple(handlers),
        log_path=log_path,
        previous_level=logger.level,
        paramiko_level=paramiko_logger.level,
    )
    for handler in handlers:
        logger.addHandler(handler)
    logger.setLevel(level)
    # Paramiko 在连接失败时会用 logger.exception 把整段 traceback 打到
    # stderr；本工具已在 Application 层输出带 stage 的结构化错误，这里压低
    # paramiko 的日志，避免控制台被重复 traceback 淹没。关闭句柄时恢复。
    paramiko_logger.setLevel(logging.CRITICAL)
    logger.info(
        "logging configured: console=%s file=%s",
        console,
        log_dir / LOG_FILENAME,
    )
    return run


__all__ = [
    "LOGGER_NAME",
    "LOG_FILENAME",
    "DeviceLoggerAdapter",
    "LogContextFilter",
    "LoggingProgressLogger",
    "LoggingProgressReporter",
    "LoggingRun",
    "RedactingFilter",
    "RedactingFormatter",
    "build_formatter",
    "device_logger",
    "get_logger",
    "logging_run",
    "progress_logger",
    "redact_mapping",
    "redact_text",
]
