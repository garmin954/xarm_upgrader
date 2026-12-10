"""进度日志端口：Application / Device / Upgrade 层只依赖这里的协议。

调用方只表达“在哪个设备、哪个模块、什么级别、什么内容”；这些调用最终
落到全局 logging、测试收集器还是直接丢弃，由注入的 ``ProgressReporter``
决定。这样测试不需要配置全局 handler，也不需要 monkeypatch 模块级函数。

``DEFAULT_PROGRESS_REPORTER`` 保持既有输出行为，但基础设施适配器在首次
使用时才延迟导入，因此导入本模块不会把 Infrastructure 依赖带进来。需要
独立控制日志落点时，在构造服务时显式传入另一个 ``ProgressReporter``。
"""

from __future__ import annotations

from typing import Protocol, cast


class ProgressLogger(Protocol):
    """某一台设备、某一个模块上下文的进度输出。"""

    def debug(self, message: str, *args: object) -> None: ...

    def info(self, message: str, *args: object) -> None: ...

    def warning(self, message: str, *args: object) -> None: ...

    def error(self, message: str, *args: object) -> None: ...


class ProgressReporter(Protocol):
    """按设备与模块创建 ``ProgressLogger``。

    这是唯一的上下文入口：调用方不持有全局 logger，也不关心 handler、
    格式或脱敏规则；换一个实现即可把同一批调用导向收集器或静默丢弃。
    """

    def for_device(self, ip: str, upgrade_module: str = "-") -> ProgressLogger: ...


class NullProgressLogger:
    """丢弃全部进度；用于不需要日志的单元测试或显式静默。"""

    __slots__ = ()

    def debug(self, message: str, *args: object) -> None:
        del message, args

    def info(self, message: str, *args: object) -> None:
        del message, args

    def warning(self, message: str, *args: object) -> None:
        del message, args

    def error(self, message: str, *args: object) -> None:
        del message, args


class NullProgressReporter:
    """始终返回静默 logger 的实现。"""

    __slots__ = ()

    def for_device(self, ip: str, upgrade_module: str = "-") -> ProgressLogger:
        del ip, upgrade_module
        return _NULL_LOGGER


_NULL_LOGGER = NullProgressLogger()
NULL_PROGRESS_REPORTER: ProgressReporter = NullProgressReporter()


class _LoggingProgressLogger:
    """默认适配器：保持原有 ``[时间][级别][IP][模块]`` 输出行为。

    基础设施日志在第一次使用时才导入；导入 ``application.progress`` 本身
    不会依赖 ``infrastructure.logging``。
    """

    __slots__ = ("_ip", "_logger", "_upgrade_module")

    def __init__(self, ip: str, upgrade_module: str) -> None:
        self._ip = ip
        self._upgrade_module = upgrade_module
        self._logger: ProgressLogger | None = None

    def _target(self) -> ProgressLogger:
        if self._logger is None:
            from xarm_upgrader.infrastructure.logging import progress_logger

            # LoggerAdapter 的 *args/**kwargs 签名与窄协议在 mypy 下不做
            # 结构匹配；运行时行为一致，这里显式收窄到 ProgressLogger。
            self._logger = cast(ProgressLogger, progress_logger(self._ip, self._upgrade_module))
        return self._logger

    def debug(self, message: str, *args: object) -> None:
        self._target().debug(message, *args)

    def info(self, message: str, *args: object) -> None:
        self._target().info(message, *args)

    def warning(self, message: str, *args: object) -> None:
        self._target().warning(message, *args)

    def error(self, message: str, *args: object) -> None:
        self._target().error(message, *args)


class _DefaultProgressReporter:
    """默认实现：每台设备/模块一个延迟初始化的 logging 适配器。"""

    __slots__ = ()

    def for_device(self, ip: str, upgrade_module: str = "-") -> ProgressLogger:
        return _LoggingProgressLogger(ip, upgrade_module)


DEFAULT_PROGRESS_REPORTER: ProgressReporter = _DefaultProgressReporter()

__all__ = [
    "DEFAULT_PROGRESS_REPORTER",
    "NULL_PROGRESS_REPORTER",
    "NullProgressLogger",
    "NullProgressReporter",
    "ProgressLogger",
    "ProgressReporter",
]
