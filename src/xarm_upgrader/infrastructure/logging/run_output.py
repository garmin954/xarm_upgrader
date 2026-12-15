"""单次操作输出生命周期 owner：隐藏 Logger、Reporter、目录与 None 适配。"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from xarm_upgrader.domain.exceptions import ConfigurationError
from xarm_upgrader.infrastructure.logging import LoggingProgressReporter, logging_run
from xarm_upgrader.progress import ProgressReporter

LogSource = logging.Logger | ProgressReporter | str | Path | None


def _noop_log_signal(message: str) -> None:
    del message


@dataclass(frozen=True, slots=True)
class OutputSession:
    """一次操作打开的进度输出与信号日志落点。"""

    reporter: ProgressReporter
    _log_signal: Callable[[str], None] = _noop_log_signal

    def log_signal(self, message: str) -> None:
        """在信号处理器内写一条即时提示；非文件输出时为空操作。"""
        self._log_signal(message)


class RunOutput:
    """统一管理一次或多次操作的输出适配与 handler 生命周期。

    ``log`` 支持 ``logging.Logger``、``ProgressReporter``、日志目录路径或
    ``None``（包 logger 默认实现）。只有日志目录形式会打开 ``logging_run()``
    并在每次 ``open()`` 结束时移除本次 handler。
    """

    def __init__(self, source: LogSource = None, *, base_dir: Path) -> None:
        self._base_dir = base_dir
        self._log_dir: Path | None = None
        self._reporter: ProgressReporter | None = None
        if source is None:
            self._reporter = LoggingProgressReporter()
        elif isinstance(source, logging.Logger):
            self._reporter = LoggingProgressReporter(logger=source)
        elif isinstance(source, (str, Path)):
            if isinstance(source, str) and not source.strip():
                raise ConfigurationError("log directory must not be empty", stage="logging")
            self._log_dir = Path(source)
        elif callable(getattr(source, "for_device", None)):
            self._reporter = source
        else:
            raise ConfigurationError(
                "log must be a logging.Logger, ProgressReporter, log directory path, or None, "
                f"got {type(source).__name__}",
                stage="logging",
            )

    @contextmanager
    def open(self) -> Iterator[OutputSession]:
        """打开一次操作的输出上下文，并在退出时释放自己创建的 handler。"""
        if self._log_dir is not None:
            log_dir = self._log_dir
            if not log_dir.is_absolute():
                log_dir = (self._base_dir / log_dir).resolve(strict=False)
            with logging_run(log_dir) as run:
                yield OutputSession(run.reporter, run.log_signal)
            return
        assert self._reporter is not None
        yield OutputSession(self._reporter)


__all__ = ["LogSource", "OutputSession", "RunOutput"]
