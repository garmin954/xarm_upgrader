"""设备端升级锁的记录与判定模型。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum


class LockState(str, Enum):
    """锁的判定结果。"""

    ABSENT = "absent"
    HELD = "held"
    STALE = "stale"
    UNREADABLE = "unreadable"
    FOREIGN = "foreign"


@dataclass(frozen=True, slots=True)
class LockRecord:
    """锁文件内容。字段全部必填，缺一即视为不可解析。"""

    pid: int
    started_at: str
    client_id: str
    task_id: str

    def __post_init__(self) -> None:
        if isinstance(self.pid, bool) or not isinstance(self.pid, int) or self.pid <= 0:
            raise ValueError(f"pid must be a positive integer, got {self.pid!r}")
        for name in ("started_at", "client_id", "task_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")

    def to_json(self) -> str:
        """序列化为单行 JSON。"""
        return json.dumps(
            {
                "pid": self.pid,
                "started_at": self.started_at,
                "client_id": self.client_id,
                "task_id": self.task_id,
            },
            ensure_ascii=False,
            sort_keys=True,
        )


@dataclass(frozen=True, slots=True)
class LockEvaluation:
    """``evaluate_lock`` 的输出。

    ``state`` 是机器可读判定；``detail`` 是给人看的原因。``record`` 只在
    解析成功时存在。
    """

    state: LockState
    record: LockRecord | None = None
    detail: str | None = None

    @property
    def may_acquire(self) -> bool:
        """只有锁不存在时才允许直接获取新锁。"""
        return self.state is LockState.ABSENT


__all__ = ["LockEvaluation", "LockRecord", "LockState"]
