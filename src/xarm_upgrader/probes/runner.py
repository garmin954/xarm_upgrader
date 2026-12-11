"""实机诊断脚本共用的 probe runner。

``scripts/hardware_*.py`` 是实机诊断入口，不属于升级主链路。它们长期各自
维护 Step 结构、异常到 error dict 的映射、会话关闭与 ``boot_id`` 读取；
同一语义一旦修正，就要在十几个脚本里重复。本模块把这几件事收敛到一处：

* ``Step`` / ``run_step`` / ``skipped_step``：统一的步骤记录；
* ``error_details``：稳定的错误码映射；
* ``close_session``：关闭失败不覆盖已有结果；
* ``read_boot_id``：重启判定使用的只读探针；
* ``ForwardingSession``：只覆盖个别方法的会话包装基类。

脚本仍保留自己的报告结构、退出码和探测流程；本模块不决定某个 probe
应该执行什么，也不碰真实设备。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from xarm_upgrader.domain.exceptions import UpgradeError
from xarm_upgrader.domain.ports import DeviceSession

#: 内核启动标识；脚本用它与重启前的值比较，判断设备是否真的重启过。
BOOT_ID_COMMAND = "cat /proc/sys/kernel/random/boot_id"


@dataclass(frozen=True, slots=True)
class Step:
    """一个诊断步骤的结果。

    ``required`` 决定失败是否影响退出码；``skipped`` 表示因前置步骤失败而
    未执行；``duration_s`` 只用于展示。字段顺序固定，``as_dict()`` 是脚本
    JSON 报告的稳定形状。
    """

    name: str
    ok: bool
    required: bool = True
    detail: Any = None
    error: dict[str, str] | None = None
    duration_s: float = 0.0
    skipped: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "required": self.required,
            "skipped": self.skipped,
            "duration_s": round(self.duration_s, 3),
            "detail": self.detail,
            "error": self.error,
        }


def error_details(exc: BaseException) -> dict[str, str]:
    """把异常转成稳定的错误码与消息；优先使用 ``UpgradeError.code``。"""
    code = getattr(exc, "code", None)
    value = getattr(code, "value", type(exc).__name__)
    return {"code": str(value), "message": str(exc)}


def run_step(
    name: str,
    action: Callable[[], Any],
    *,
    serialize: Callable[[Any], Any] | None = None,
    required: bool = True,
) -> Step:
    """执行一个步骤并记录结果。

    诊断脚本不应因为某个探针失败而丢掉后续结果：这里捕获所有异常，写入
    ``error_details``。``serialize`` 只负责把返回值转成可 JSON 序列化的
    detail；序列化失败视为该步骤失败，但不掩盖“动作本身成功”这一事实
    ——报告里用 ``SERIALIZATION_ERROR`` 区分。
    """
    started = time.monotonic()
    try:
        value = action()
    except UpgradeError as exc:
        return Step(
            name=name,
            ok=False,
            required=required,
            error={"code": exc.code.value, "message": str(exc)},
            duration_s=time.monotonic() - started,
        )
    except Exception as exc:  # 诊断脚本：未知异常也要记录，否则后续步骤全被吞掉
        return Step(
            name=name,
            ok=False,
            required=required,
            error=error_details(exc),
            duration_s=time.monotonic() - started,
        )
    try:
        detail = serialize(value) if serialize is not None else value
    except Exception as exc:  # 序列化失败不能掩盖"读取本身成功"
        return Step(
            name=name,
            ok=False,
            required=required,
            error={"code": "SERIALIZATION_ERROR", "message": str(exc)},
            duration_s=time.monotonic() - started,
        )
    return Step(
        name=name,
        ok=True,
        required=required,
        detail=detail,
        duration_s=time.monotonic() - started,
    )


def skipped_step(name: str, *, reason: str, required: bool = True) -> Step:
    """记录一个因前置步骤失败而未执行的步骤。"""
    return Step(
        name=name,
        ok=False,
        required=required,
        skipped=True,
        error={"code": "SKIPPED", "message": f"not attempted: {reason}"},
    )


def close_session(
    session: DeviceSession,
    steps: list[Step],
    *,
    required_on_success: bool = True,
) -> None:
    """关闭会话并追加 ``close`` 步骤。

    关闭失败只记录，不覆盖此前已经完成的探测结果；失败步骤固定为
    ``required=False``，因为会话关闭失败不应把一次成功的只读诊断判成失败。
    """
    try:
        session.close()
    except Exception as exc:
        steps.append(Step("close", False, required=False, error=error_details(exc)))
    else:
        steps.append(Step("close", True, required=required_on_success))


def read_boot_id(session: DeviceSession, timeout_s: float) -> str | None:
    """读取内核 ``boot_id``；失败或空值返回 ``None``。"""
    result = session.execute_command(BOOT_ID_COMMAND, timeout_s=timeout_s)
    if not result.succeeded:
        return None
    value = result.stdout.strip()
    return value or None


class ForwardingSession:
    """按原样转发未知属性的会话包装基类。

    诊断脚本常用“只覆盖一两个方法、其余全部委托”的包装；子类只需要实现
    被改变的方法，不再重复 ``__init__`` 与 ``__getattr__``。
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


__all__ = [
    "BOOT_ID_COMMAND",
    "ForwardingSession",
    "Step",
    "close_session",
    "error_details",
    "read_boot_id",
    "run_step",
    "skipped_step",
]
