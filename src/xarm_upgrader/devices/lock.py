"""设备端升级锁，记录 PID、启动时间、客户端标识与任务 ID。

锁存在时必须核实持有进程与任务状态，不得仅因文件存在就删除：内容损坏或
由其他客户端写入时拒绝；持有进程存活时拒绝；进程已退出返回 ``STALE``，
由调用方显式决定是否清除。PID 属于客户端所在机器而非设备，跨机器无法
核实，按占用处理。锁只能约束遵守同一协议的工具，挡不住第三方或人工操作。
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import PurePosixPath

from xarm_upgrader.domain.exceptions import ConfigurationError, DeviceBusyError

DEFAULT_LOCK_PATH = "/run/xarm_upgrade.lock"
#: 暂存目录：``/run`` 属 root，SFTP 以普通用户写不进去。
STAGING_DIRECTORY = "/tmp"
#: 锁内容上限，防止读取超大文件；正常记录不足 1 KB。
MAX_LOCK_BYTES = 64 * 1024
_PID_PATTERN = re.compile(r"^[0-9]+$")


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


def parse_lock(raw: str) -> LockRecord | None:
    """解析锁文件内容；不合法时返回 ``None`` 而不是抛异常。

    调用方需要区分"读不到"和"内容坏了"时自行检查返回值与原始文本。
    """
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    pid = payload.get("pid")
    if isinstance(pid, str) and _PID_PATTERN.match(pid.strip()):
        pid = int(pid.strip())
    try:
        return LockRecord(
            pid=pid,  # type: ignore[arg-type]
            started_at=payload.get("started_at"),  # type: ignore[arg-type]
            client_id=payload.get("client_id"),  # type: ignore[arg-type]
            task_id=payload.get("task_id"),  # type: ignore[arg-type]
        )
    except (ValueError, TypeError):
        return None


def evaluate_lock(
    raw: str | None,
    *,
    is_pid_alive: Callable[[int], bool],
    local_client_id: str | None = None,
) -> LockEvaluation:
    """判定设备上的锁状态。

    ``raw`` 为 ``None`` 表示锁文件不存在；``is_pid_alive`` 由调用方实现，
    本函数不执行任何 I/O。``local_client_id`` 给出时，锁若由其他客户端写入
    则返回 ``FOREIGN``：其 PID 属于另一台机器，无法在本机核实。
    """
    if raw is None:
        return LockEvaluation(state=LockState.ABSENT)
    record = parse_lock(raw)
    if record is None:
        return LockEvaluation(
            state=LockState.UNREADABLE,
            detail=(
                "lock file exists but its content is not a valid lock record; "
                "refusing to delete a lock whose holder cannot be identified"
            ),
        )
    if local_client_id is not None and record.client_id != local_client_id:
        return LockEvaluation(
            state=LockState.FOREIGN,
            record=record,
            detail=(
                f"lock was written by another client ({record.client_id!r}); its pid "
                f"{record.pid} belongs to that machine and cannot be verified here "
                f"(task={record.task_id}, started_at={record.started_at}) — inspect the "
                "device before removing the lock"
            ),
        )
    if is_pid_alive(record.pid):
        return LockEvaluation(
            state=LockState.HELD,
            record=record,
            detail=(
                f"another upgrade is in progress: pid={record.pid}, "
                f"task={record.task_id}, client={record.client_id}, "
                f"started_at={record.started_at}"
            ),
        )
    return LockEvaluation(
        state=LockState.STALE,
        record=record,
        detail=(
            f"lock holder pid={record.pid} is not running (task={record.task_id}, "
            f"started_at={record.started_at}); the lock was left behind, possibly "
            "by an interrupted upgrade — inspect the device before removing it"
        ),
    )


def ensure_may_acquire(evaluation: LockEvaluation) -> None:
    """在获取锁之前调用；不可获取时抛 ``DeviceBusyError``。

    ``STALE`` 与 ``FOREIGN`` 都抛异常：清除残留锁是一个需要人确认的决定，
    不能由工具自动完成；``FOREIGN`` 则连"是否残留"都无法判断。
    """
    if evaluation.state is LockState.ABSENT:
        return
    if evaluation.state is LockState.STALE:
        raise DeviceBusyError(
            "a stale upgrade lock is present and must be inspected and removed manually: "
            + (evaluation.detail or "unknown"),
            stage="lock",
        )
    if evaluation.state is LockState.FOREIGN:
        raise DeviceBusyError(
            "the upgrade lock was written by a different client and cannot be verified: "
            + (evaluation.detail or "unknown"),
            stage="lock",
        )
    raise DeviceBusyError(
        evaluation.detail or f"device lock is not available: {evaluation.state.value}",
        stage="lock",
    )


def validate_lock_path(path: str) -> str:
    """校验锁路径是绝对 POSIX 路径且不含 ``..``。"""
    if not path or "\x00" in path:
        raise ConfigurationError("lock path must not be empty", stage="lock")
    if not path.startswith("/"):
        raise ConfigurationError(
            f"lock path must be absolute: {path!r}",
            stage="lock",
        )
    if ".." in path.split("/"):
        raise ConfigurationError(
            f"lock path must not contain '..': {path!r}",
            stage="lock",
        )
    return path


class UpgradeLock:
    """通过注入的远程读写回调管理设备锁。

    ``write_text`` 必须是文件上传（SFTP），不能用 ``echo '<json>' > file``
    之类拼接命令：``client_id`` / ``task_id`` 若含单引号会破坏 shell 命令。
    """

    def __init__(
        self,
        *,
        path: str = DEFAULT_LOCK_PATH,
        run: Callable[[str], str],
        write_text: Callable[[str, str], None],
        is_pid_alive: Callable[[int], bool],
        client_id: str | None = None,
    ) -> None:
        self._path = validate_lock_path(path)
        self._run = run
        self._write_text = write_text
        self._is_pid_alive = is_pid_alive
        self._client_id = client_id

    @property
    def path(self) -> str:
        return self._path

    def inspect(self) -> LockEvaluation:
        """读取并判定当前锁状态。"""
        raw = self._read()
        return evaluate_lock(
            raw,
            is_pid_alive=self._is_pid_alive,
            local_client_id=self._client_id,
        )

    def acquire(self, record: LockRecord) -> None:
        """写入锁；已被占用或存在残留时抛 ``DeviceBusyError``。

        ``STALE`` 不自动清除：先由操作员确认设备状态，再手动删除。
        """
        ensure_may_acquire(self.inspect())
        self._write(record.to_json())

    def release(self, record: LockRecord) -> None:
        """释放锁，但只在锁仍属于自己时删除。

        比对 PID、任务 ID 与客户端标识；任一项不匹配说明锁已被他人接管，
        删除会误伤。``client_id`` 尤其关键：不同机器上的 PID 可能恰好相同。
        """
        current = parse_lock(self._read() or "")
        if current is None:
            return
        if (
            current.pid,
            current.task_id,
            current.client_id,
        ) != (
            record.pid,
            record.task_id,
            record.client_id,
        ):
            raise DeviceBusyError(
                "refusing to release a lock owned by another task: "
                f"expected client={record.client_id!r} task={record.task_id}, "
                f"found client={current.client_id!r} task={current.task_id}",
                stage="lock",
            )
        self._run(f"rm -f {self._path}")

    def _read(self) -> str | None:
        """返回锁文件内容；不存在返回 ``None``。

        用 ``test -f`` 判定存在性，再用 ``cat`` 读取，避免 ``cat`` 的错误
        输出被误当作锁内容。
        """
        exists = self._run(f"test -f {self._path} && echo present || echo absent").strip()
        if exists.endswith("absent"):
            return None
        content = self._run(f"cat {self._path}")
        if len(content.encode("utf-8")) > MAX_LOCK_BYTES:
            raise DeviceBusyError(
                f"lock file {self._path} exceeds {MAX_LOCK_BYTES} bytes; refusing to parse it",
                stage="lock",
            )
        return content

    def _write(self, payload: str) -> None:
        """经 SFTP 写入锁文件，不经 shell 拼接。

        暂存文件放在 ``/tmp``：``/run`` 属于 root，SFTP 以普通用户身份无法
        直接写入。写入后用 ``mv`` 移到正式位置，中途断开只会留下 ``/tmp``
        下的半截文件，不会污染 ``/run``。先写暂存再 ``mv`` 可避免直接覆盖时
        留下半截 JSON 而被判为 ``UNREADABLE``。
        """
        staging = self._staging_path()
        self._write_text(staging, payload)
        self._run(f"mv {staging} {self._path}")

    def _staging_path(self) -> str:
        """暂存文件路径；带 PID 避免多台机器同名冲突。"""
        name = PurePosixPath(self._path).name
        return f"{STAGING_DIRECTORY}/{name}.{os.getpid()}.tmp"


__all__ = [
    "DEFAULT_LOCK_PATH",
    "MAX_LOCK_BYTES",
    "STAGING_DIRECTORY",
    "LockEvaluation",
    "LockRecord",
    "LockState",
    "UpgradeLock",
    "ensure_may_acquire",
    "evaluate_lock",
    "parse_lock",
    "validate_lock_path",
]
