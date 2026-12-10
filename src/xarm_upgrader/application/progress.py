"""进度日志端口：Application / Device / Upgrade 层只依赖这里的协议。

调用方只表达“在哪个设备、哪个模块、发生了什么”；这些调用最终落到全局
logging、测试收集器还是直接丢弃，由注入的 ``ProgressReporter`` 决定。
这样测试不需要配置全局 handler，也不需要 monkeypatch 模块级函数。

主链路（runner / orchestrator / batch）使用 ``ProgressEvent`` 表达结构化
字段（stage、item、index/total、duration、attempts、error_code 等）；
``ProgressRenderer`` 决定文本格式。测试可以直接断言字段，而不是英文散文。
installer 内部的自由文本仍可用 ``info`` / ``warning`` / ``error`` 输出。

``DEFAULT_PROGRESS_REPORTER`` 保持既有输出行为，但基础设施适配器在首次
使用时才延迟导入，因此导入本模块不会把 Infrastructure 依赖带进来。需要
独立控制日志落点时，在构造服务时显式传入另一个 ``ProgressReporter``。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol, cast

ProgressLevel = Literal["debug", "info", "warning", "error"]


@dataclass(frozen=True, slots=True)
class ProgressEvent:
    """一条结构化进度事件。

    ``name`` 是稳定的事件名；``stage`` / ``item`` / ``index`` / ``total`` /
    ``duration_s`` / ``attempts`` / ``error_code`` 等字段供测试和机器审计
    断言。低频扩展字段放在 ``fields``，由 renderer 统一决定是否展示。
    调用点不再拼日志句子，文本只由 ``ProgressRenderer`` 生成。
    """

    name: str
    level: ProgressLevel = "info"
    stage: str | None = None
    item: str | None = None
    index: int | None = None
    total: int | None = None
    duration_s: float | None = None
    attempts: int | None = None
    error_code: str | None = None
    state: str | None = None
    current_version: str | None = None
    target_version: str | None = None
    detail: str | None = None
    fields: tuple[tuple[str, str], ...] = ()


class ProgressRenderer(Protocol):
    """把结构化事件渲染成一行文本。"""

    def render(self, event: ProgressEvent) -> str: ...


class ProgressLogger(Protocol):
    """某一台设备、某一个模块上下文的进度输出。"""

    def emit(self, event: ProgressEvent) -> None: ...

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


# ---------------------------------------------------------------------------
# 文本 renderer：所有主链路日志句子的唯一来源
# ---------------------------------------------------------------------------


def _field(event: ProgressEvent, key: str) -> str:
    """取扩展字段；不存在时返回空字符串。"""
    for name, value in event.fields:
        if name == key:
            return value
    return ""


def _position(event: ProgressEvent) -> str:
    if event.index is None or event.total is None:
        return "-"
    return f"{event.index}/{event.total}"


def _seconds(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f}s"


def _render_batch_start(event: ProgressEvent) -> str:
    return f"batch start: {_field(event, 'devices')} device(s), config={_field(event, 'config')}"


def _render_batch_finish(event: ProgressEvent) -> str:
    duration = 0.0 if event.duration_s is None else event.duration_s
    return (
        f"batch finished: {_field(event, 'succeeded')}/{_field(event, 'total')} "
        f"device(s) succeeded, cancelled={_field(event, 'cancelled')}, "
        f"duration={duration:.1f}s"
    )


def _render_device_start(event: ProgressEvent) -> str:
    return f"device {_position(event)}: connecting and building the plan"


def _render_device_not_started(event: ProgressEvent) -> str:
    return f"device {_position(event)}: not started because cancellation was requested"


def _render_device_close_failed(event: ProgressEvent) -> str:
    return f"session close or lock release failed: {event.detail or '-'}"


def _render_device_finish(event: ProgressEvent) -> str:
    duration = "-" if event.duration_s is None else f"{event.duration_s:.1f}s"
    state = event.state or "-"
    position = _position(event)
    if state in ("SUCCESS", "NO_UPGRADE_REQUIRED"):
        return f"device {position}: {state} ({duration})"
    if state == "STOPPED":
        detail = event.detail or "cancellation requested"
        return f"device {position}: {state} ({duration}): {detail}"
    code = "" if event.error_code is None else f" [{event.error_code}]"
    failed_modules = _field(event, "failed_modules")
    prefix = f"{failed_modules}: " if failed_modules else ""
    detail = event.detail or "no detail"
    return f"device {position}: {state}{code} ({duration}): {prefix}{detail}"


def _render_stage_start(event: ProgressEvent) -> str:
    return f"{event.stage}: {event.detail or ''}".rstrip()


def _render_stage_failed(event: ProgressEvent) -> str:
    return f"{event.stage} failed [{event.error_code or '-'}]: {event.detail or ''}".rstrip()


def _render_stage_cancelled(event: ProgressEvent) -> str:
    return f"{event.stage} cancelled: {event.detail or ''}".rstrip()


def _render_plan(event: ProgressEvent) -> str:
    return f"plan: {event.detail or ''}; requires_reboot={_field(event, 'requires_reboot')}"


def _render_plan_warning(event: ProgressEvent) -> str:
    return f"plan warning: {event.detail or ''}"


def _render_lock(event: ProgressEvent) -> str:
    if event.name == "lock.acquiring":
        return "lock: acquiring the device upgrade lock"
    return "lock: acquired"


def _render_reboot_sending(event: ProgressEvent) -> str:
    return (
        "reboot: all modules installed; sending the single controller reboot "
        f"(wait up to {_field(event, 'timeout_s')}s)"
    )


def _render_reboot_failed(event: ProgressEvent) -> str:
    return (
        f"reboot: the controller did not become ready after {_seconds(event.duration_s)}: "
        f"{event.detail or 'no detail'}"
    )


def _render_reboot_ready(event: ProgressEvent) -> str:
    return f"reboot: controller ready after {_seconds(event.duration_s)}"


def _render_verification_failed(event: ProgressEvent) -> str:
    return (
        f"verification: {_field(event, 'mismatched')} module(s) did not match the target: "
        f"{event.detail or ''}".rstrip()
    )


def _render_verification_ok(event: ProgressEvent) -> str:
    del event
    return "verification: every enabled module matches its target version"


def _render_cleanup_warning(event: ProgressEvent) -> str:
    return f"cleanup: {event.detail or ''}"


def _render_cleanup_done(event: ProgressEvent) -> str:
    del event
    return "cleanup: post-verification cleanup completed"


def _render_module_skipped(event: ProgressEvent) -> str:
    return f"module {_position(event)}: skipped, already at {event.current_version or '-'}"


def _render_module_cancelled(event: ProgressEvent) -> str:
    return f"module {_position(event)}: cancelled before it started; no write performed"


def _render_module_start(event: ProgressEvent) -> str:
    return (
        f"module {_position(event)}: installing {event.current_version or '-'} -> "
        f"{event.target_version or '-'}"
    )


def _render_module_installed(event: ProgressEvent) -> str:
    return f"module {_position(event)}: installed in {_seconds(event.duration_s)}"


def _render_module_stopped(event: ProgressEvent) -> str:
    return f"module {_position(event)}: stopped after cancellation ({_seconds(event.duration_s)})"


def _render_module_failed(event: ProgressEvent) -> str:
    code = "" if event.error_code is None else f" [{event.error_code}]"
    return (
        f"module {_position(event)}: failed in {_seconds(event.duration_s)}{code} "
        f"(target {event.target_version or '-'})"
    )


def _render_verification_module_failed(event: ProgressEvent) -> str:
    return f"verification failed: {event.detail or 'no detail'}"


def _render_verification_module_verified(event: ProgressEvent) -> str:
    return f"verified {event.detail or '-'}"


def _render_verification_module_unchanged(event: ProgressEvent) -> str:
    return f"unchanged {event.detail or '-'} (skipped)"


def _render_generic(event: ProgressEvent) -> str:
    parts: list[str] = [event.name]
    for key in ("stage", "item", "state", "current_version", "target_version", "error_code"):
        value = getattr(event, key)
        if value:
            parts.append(f"{key}={value}")
    if event.index is not None and event.total is not None:
        parts.append(f"index={event.index}/{event.total}")
    if event.duration_s is not None:
        parts.append(f"duration={event.duration_s:.1f}s")
    if event.attempts is not None:
        parts.append(f"attempts={event.attempts}")
    parts.extend(f"{key}={value}" for key, value in event.fields)
    if event.detail:
        parts.append(event.detail)
    return " ".join(parts)


_RENDERERS: dict[str, Callable[[ProgressEvent], str]] = {
    "batch.start": _render_batch_start,
    "batch.finish": _render_batch_finish,
    "device.start": _render_device_start,
    "device.not_started": _render_device_not_started,
    "device.close_failed": _render_device_close_failed,
    "device.finish": _render_device_finish,
    "stage.start": _render_stage_start,
    "stage.failed": _render_stage_failed,
    "stage.cancelled": _render_stage_cancelled,
    "plan": _render_plan,
    "plan.warning": _render_plan_warning,
    "lock.acquiring": _render_lock,
    "lock.acquired": _render_lock,
    "reboot.sending": _render_reboot_sending,
    "reboot.failed": _render_reboot_failed,
    "reboot.ready": _render_reboot_ready,
    "verification.failed": _render_verification_failed,
    "verification.ok": _render_verification_ok,
    "cleanup.warning": _render_cleanup_warning,
    "cleanup.done": _render_cleanup_done,
    "module.skipped": _render_module_skipped,
    "module.cancelled": _render_module_cancelled,
    "module.start": _render_module_start,
    "module.installed": _render_module_installed,
    "module.stopped": _render_module_stopped,
    "module.failed": _render_module_failed,
    "module.verification_failed": _render_verification_module_failed,
    "module.verified": _render_verification_module_verified,
    "module.unchanged": _render_verification_module_unchanged,
}


class TextProgressRenderer:
    """把事件渲染成既有的可读日志文本。"""

    __slots__ = ()

    def render(self, event: ProgressEvent) -> str:
        renderer = _RENDERERS.get(event.name)
        if renderer is None:
            return _render_generic(event)
        return renderer(event)


_TEXT_RENDERER = TextProgressRenderer()


def render_progress_event(event: ProgressEvent) -> str:
    """便捷函数：用默认文本 renderer 渲染事件。"""
    return _TEXT_RENDERER.render(event)


# ---------------------------------------------------------------------------
# 实现
# ---------------------------------------------------------------------------


class NullProgressLogger:
    """丢弃全部进度；用于不需要日志的单元测试或显式静默。"""

    __slots__ = ()

    def emit(self, event: ProgressEvent) -> None:
        del event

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

    def emit(self, event: ProgressEvent) -> None:
        text = _TEXT_RENDERER.render(event)
        target = self._target()
        if event.level == "debug":
            target.debug(text)
        elif event.level == "warning":
            target.warning(text)
        elif event.level == "error":
            target.error(text)
        else:
            target.info(text)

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
    "ProgressEvent",
    "ProgressLevel",
    "ProgressLogger",
    "ProgressRenderer",
    "ProgressReporter",
    "TextProgressRenderer",
    "render_progress_event",
]
