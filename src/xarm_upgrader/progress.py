"""进度日志端口：跨层共享模块，放在包根以保持依赖方向。

调用方只描述设备、模块和事件；输出落到全局 logging、测试收集器还是直接
丢弃，由注入的 ``ProgressReporter`` 决定。主链路使用 ``ProgressEvent``
表达结构化字段，installer 内部自由文本仍可用 ``info`` / ``warning`` /
``error``。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

ProgressLevel = Literal["debug", "info", "warning", "error"]


@dataclass(frozen=True, slots=True)
class ProgressEvent:
    """一条结构化进度事件。

    ``name`` 是稳定事件名；结构化字段供测试与审计断言，低频扩展放
    ``fields``，文本只由 ``ProgressRenderer`` 生成。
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
    """按设备与模块创建 ``ProgressLogger``，是唯一的上下文入口。

    换一个实现即可把同一批调用导向收集器或静默丢弃。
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


def _render_batch_cancelled(event: ProgressEvent) -> str:
    return event.detail or "batch cancelled by the operator"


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


def _render_lock_release_failed(event: ProgressEvent) -> str:
    return f"lock: {event.detail or 'releasing the device lock before reboot failed'}"


def _render_reboot_sending(event: ProgressEvent) -> str:
    return (
        "reboot: all modules installed; sending the single controller reboot "
        f"(wait up to {_field(event, 'timeout_s')}s)"
    )


def _render_reboot_skipped(event: ProgressEvent) -> str:
    return f"reboot skipped: {event.detail or 'controller reboot skipped by request'}"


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
    "batch.cancelled": _render_batch_cancelled,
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
    "lock.release_failed": _render_lock_release_failed,
    "reboot.sending": _render_reboot_sending,
    "reboot.skipped": _render_reboot_skipped,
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


class _DefaultProgressReporter:
    """默认实现：首次 ``for_device`` 时才导入 infrastructure 的日志适配器。"""

    __slots__ = ()

    def for_device(self, ip: str, upgrade_module: str = "-") -> ProgressLogger:
        from xarm_upgrader.infrastructure.logging import LoggingProgressReporter

        return LoggingProgressReporter().for_device(ip, upgrade_module)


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
