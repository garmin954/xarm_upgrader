"""日志配置：脱敏与设备上下文。"""

from __future__ import annotations

import logging
import os
import re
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
BATCH_LOG_PREFIX = "batch_"
SUMMARY_LOG_SUFFIX = "_summary.log"
DEVICE_LOG_SUFFIX = ".log"
LOG_FORMAT = "[%(asctime)s] [%(levelname)s] [%(ip)s] [%(upgrade_module)s] %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_MAX_LOG_BYTES = 10 * 1024 * 1024
_LOG_BACKUP_COUNT = 5
# 汇总日志只保留批次级记录与设备计划/最终结果，逐模块明细进入各 IP 的明细日志。
_SUMMARY_EVENTS = frozenset({"plan", "device.finish", "device.not_started", "device.close_failed"})
_UNSAFE_FILENAME = re.compile(r"[^0-9A-Za-z._-]")


def build_formatter() -> logging.Formatter:
    """返回统一格式、带脱敏的日志行格式化器。"""
    return RedactingFormatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT)


def get_logger() -> logging.Logger:
    """返回包 logger，不配置 handler。"""
    return logging.getLogger(LOGGER_NAME)


def _safe_log_stem(value: str) -> str:
    """把设备 IP 转成安全的文件名主干，防止路径穿越。"""
    stem = _UNSAFE_FILENAME.sub("_", value).strip(".")
    return stem or "unknown"


def device_log_path(log_dir: Path, ip: str) -> Path:
    """返回指定设备 IP 的独立明细日志路径。"""
    return log_dir / f"{_safe_log_stem(ip)}{DEVICE_LOG_SUFFIX}"


def _new_summary_path(log_dir: Path, *, now: datetime | None = None) -> Path:
    """为本次批次生成唯一的汇总日志路径。"""
    timestamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S_%f")
    path = log_dir / f"{BATCH_LOG_PREFIX}{timestamp}{SUMMARY_LOG_SUFFIX}"
    index = 1
    while path.exists():
        path = log_dir / f"{BATCH_LOG_PREFIX}{timestamp}_{index}{SUMMARY_LOG_SUFFIX}"
        index += 1
    return path


class BatchSummaryFilter(logging.Filter):
    """只放行批次级记录与设备计划/最终结果记录。"""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "ip", "-") == "-":
            return True
        return getattr(record, "progress_event", None) in _SUMMARY_EVENTS


class PerDeviceFileHandler(logging.Handler):
    """按日志记录的 IP 路由到独立滚动文件。

    没有 IP（``-``）的批次级记录不写入设备明细；每个 IP 的文件在第一次
    出现该设备记录时惰性创建，并由本 handler 统一关闭。
    """

    def __init__(self, log_dir: Path, *, formatter: logging.Formatter) -> None:
        super().__init__()
        self._log_dir = log_dir
        self._formatter = formatter
        self._handlers: dict[str, RotatingFileHandler] = {}

    def emit(self, record: logging.LogRecord) -> None:
        ip = getattr(record, "ip", "-")
        if not isinstance(ip, str) or ip in ("", "-"):
            return
        try:
            handler = self._handlers.get(ip)
            if handler is None:
                handler = RotatingFileHandler(
                    device_log_path(self._log_dir, ip),
                    maxBytes=_MAX_LOG_BYTES,
                    backupCount=_LOG_BACKUP_COUNT,
                    encoding="utf-8",
                )
                handler.setFormatter(self._formatter)
                self._handlers[ip] = handler
            handler.handle(record)
        except OSError:
            # 单个设备日志创建/写入失败不应中断升级流程；按 logging 约定报告。
            self.handleError(record)

    def flush(self) -> None:
        self.acquire()
        try:
            for handler in self._handlers.values():
                handler.flush()
        finally:
            self.release()

    def close(self) -> None:
        self.acquire()
        try:
            for handler in self._handlers.values():
                handler.close()
            self._handlers.clear()
        finally:
            self.release()
        super().close()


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
        # 汇总日志按事件名筛出计划与设备最终结果；明细日志仍保留全部进度。
        # 仅设备上下文适配器支持 extra 字段；测试替身仍按普通日志方法调用。
        extra = {"progress_event": event.name}
        if event.level == "debug":
            if isinstance(self._adapter, DeviceLoggerAdapter):
                self._adapter.debug(text, extra=extra)
            else:
                self._adapter.debug(text)
        elif event.level == "warning":
            if isinstance(self._adapter, DeviceLoggerAdapter):
                self._adapter.warning(text, extra=extra)
            else:
                self._adapter.warning(text)
        elif event.level == "error":
            if isinstance(self._adapter, DeviceLoggerAdapter):
                self._adapter.error(text, extra=extra)
            else:
                self._adapter.error(text)
        else:
            if isinstance(self._adapter, DeviceLoggerAdapter):
                self._adapter.info(text, extra=extra)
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
    """把进度报告写入一个已配置的 logger。

    ``logger`` 缺省为包 logger，库调用方也可传入自己的 logger；``renderer``
    缺省为文本 renderer，传入其它 ``ProgressRenderer`` 即可切换渲染方式。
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

    @property
    def summary_path(self) -> Path:
        """本次批次的汇总日志文件路径。"""
        return self._log_path

    def log_signal(self, message: str) -> None:
        """在信号处理器内把一条 WARNING 追加到日志文件。

        处理器内不能走 ``logging``，否则可能再次申请同一个 handler 锁而死锁；
        这里用独立文件描述符短时追加，不长期持有 fd，不影响日志轮转。所有
        文件错误都静默忽略，处理器不能抛异常。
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
    """为一次运行创建 handler，返回可关闭的句柄。

    文件输出拆成两份：本次批次一份带时间戳的汇总日志，以及按设备 IP
    独立写入的明细日志；两者都使用与终端相同的格式与脱敏规则。
    """
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        summary_path = _new_summary_path(log_dir)
        summary_handler = RotatingFileHandler(
            summary_path,
            maxBytes=_MAX_LOG_BYTES,
            backupCount=_LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
    except OSError as exc:
        raise ResourceValidationError(
            f"cannot initialise log directory {log_dir}: {exc}",
            stage="logging",
            cause=exc,
        ) from exc

    formatter = build_formatter()
    summary_handler.setFormatter(formatter)
    summary_handler.addFilter(RedactingFilter())
    summary_handler.addFilter(LogContextFilter())
    summary_handler.addFilter(BatchSummaryFilter())

    device_handler = PerDeviceFileHandler(log_dir, formatter=formatter)
    device_handler.addFilter(RedactingFilter())
    device_handler.addFilter(LogContextFilter())

    handlers: list[logging.Handler] = [summary_handler, device_handler]
    if console:
        console_handler = logging.StreamHandler(stream=sys.stderr)
        console_handler.setFormatter(formatter)
        console_handler.addFilter(RedactingFilter())
        console_handler.addFilter(LogContextFilter())
        handlers.append(console_handler)

    logger = get_logger()
    paramiko_logger = logging.getLogger("paramiko")
    run = LoggingRun(
        logger,
        tuple(handlers),
        log_path=summary_path,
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
        "logging configured: console=%s summary=%s device_logs=%s",
        console,
        summary_path,
        log_dir / f"<ip>{DEVICE_LOG_SUFFIX}",
    )
    return run


__all__ = [
    "BATCH_LOG_PREFIX",
    "DEVICE_LOG_SUFFIX",
    "LOGGER_NAME",
    "SUMMARY_LOG_SUFFIX",
    "BatchSummaryFilter",
    "DeviceLoggerAdapter",
    "LogContextFilter",
    "LoggingProgressLogger",
    "LoggingProgressReporter",
    "LoggingRun",
    "PerDeviceFileHandler",
    "RedactingFilter",
    "RedactingFormatter",
    "build_formatter",
    "device_log_path",
    "device_logger",
    "get_logger",
    "logging_run",
    "progress_logger",
    "redact_mapping",
    "redact_text",
]
