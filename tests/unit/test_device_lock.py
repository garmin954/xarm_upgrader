"""设备端升级锁的单元测试。

不连接设备：``run`` 与 ``write_text`` 都是假回调。
"""

from __future__ import annotations

import json

import pytest

from xarm_upgrader.devices.lock import (
    DEFAULT_LOCK_PATH,
    MAX_LOCK_BYTES,
    LockEvaluation,
    LockRecord,
    LockState,
    UpgradeLock,
    ensure_may_acquire,
    evaluate_lock,
    parse_lock,
    validate_lock_path,
)
from xarm_upgrader.domain.exceptions import ConfigurationError, DeviceBusyError


def _record(pid: int = 1234, task_id: str = "task-abc") -> LockRecord:
    return LockRecord(
        pid=pid,
        started_at="2026-12-03T10:00:00Z",
        client_id="batch-runner@host-a",
        task_id=task_id,
    )


class FakeRemote:
    """模拟设备上的 lock 文件与命令。"""

    def __init__(self, content: str | None = None) -> None:
        self.files: dict[str, str] = {}
        if content is not None:
            self.files[DEFAULT_LOCK_PATH] = content
        self.commands: list[str] = []
        self.writes: list[tuple[str, str]] = []

    def run(self, command: str) -> str:
        self.commands.append(command)
        if command.startswith("test -f "):
            path = command.split()[2]
            return "present\n" if path in self.files else "absent\n"
        if command.startswith("cat "):
            path = command.split()[1]
            return self.files.get(path, "")
        if command.startswith("if (set -C; cat "):
            head = command[len("if (set -C; cat ") :]
            source, rest = head.split(" > ", 1)
            target = rest.split(")", 1)[0]
            staging = command.rsplit("rm -f ", 1)[1]
            if target in self.files:
                outcome = "exists\n"
            elif source in self.files:
                self.files[target] = self.files.pop(source)
                outcome = "created\n"
            else:
                outcome = "failed\n"
            self.files.pop(staging, None)
            return outcome
        if command.startswith("rm -f "):
            path = command.split()[2]
            self.files.pop(path, None)
            return ""
        if command.startswith("mv "):
            _, source, target = command.split()
            self.files[target] = self.files.pop(source)
            return ""
        raise AssertionError(f"unexpected command: {command}")

    def write_text(self, path: str, payload: str) -> None:
        self.writes.append((path, payload))
        self.files[path] = payload


def _lock(remote: FakeRemote, *, alive: set[int] | None = None) -> UpgradeLock:
    alive_pids = set() if alive is None else alive
    return UpgradeLock(
        run=remote.run,
        write_text=remote.write_text,
        is_pid_alive=lambda pid: pid in alive_pids,
    )


# ---------------------------------------------------------------------------
# 记录模型
# ---------------------------------------------------------------------------


def test_record_round_trips_through_json() -> None:
    record = _record()
    parsed = parse_lock(record.to_json())
    assert parsed == record


def test_record_rejects_invalid_fields() -> None:
    with pytest.raises(ValueError):
        LockRecord(pid=0, started_at="t", client_id="c", task_id="x")
    with pytest.raises(ValueError):
        LockRecord(pid=True, started_at="t", client_id="c", task_id="x")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        LockRecord(pid=1, started_at="", client_id="c", task_id="x")


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "not json",
        "[]",
        '{"pid": 1}',
        '{"pid": -5, "started_at": "t", "client_id": "c", "task_id": "x"}',
        '{"pid": "abc", "started_at": "t", "client_id": "c", "task_id": "x"}',
        '{"pid": 1, "started_at": null, "client_id": "c", "task_id": "x"}',
    ],
)
def test_parse_lock_rejects_malformed_payloads(raw: str) -> None:
    assert parse_lock(raw) is None


def test_parse_lock_accepts_numeric_string_pid() -> None:
    """不同 shell 的 ``cat`` 可能把数字读成字符串；这是可接受的等价形式。"""
    payload = json.dumps({"pid": "4321", "started_at": "t", "client_id": "c", "task_id": "x"})
    record = parse_lock(payload)
    assert record is not None
    assert record.pid == 4321


# ---------------------------------------------------------------------------
# 判定规则
# ---------------------------------------------------------------------------


def test_absent_lock_may_be_acquired() -> None:
    evaluation = evaluate_lock(None, is_pid_alive=lambda _pid: False)
    assert evaluation.state is LockState.ABSENT
    assert evaluation.may_acquire is True
    ensure_may_acquire(evaluation)  # 不抛异常


def test_held_lock_is_busy() -> None:
    raw = _record(pid=999, task_id="other-task").to_json()
    evaluation = evaluate_lock(raw, is_pid_alive=lambda pid: pid == 999)

    assert evaluation.state is LockState.HELD
    assert evaluation.may_acquire is False
    assert "other-task" in (evaluation.detail or "")
    assert "999" in (evaluation.detail or "")
    with pytest.raises(DeviceBusyError):
        ensure_may_acquire(evaluation)


def test_stale_lock_is_not_auto_removed() -> None:
    """持有进程已退出 ≠ 可以自动删锁：设备可能停在中间状态。"""
    raw = _record(pid=999, task_id="crashed-task").to_json()
    evaluation = evaluate_lock(raw, is_pid_alive=lambda _pid: False)

    assert evaluation.state is LockState.STALE
    assert evaluation.may_acquire is False
    assert "crashed-task" in (evaluation.detail or "")
    with pytest.raises(DeviceBusyError) as caught:
        ensure_may_acquire(evaluation)
    assert "stale" in str(caught.value).lower()


def test_unparseable_lock_blocks_instead_of_being_deleted() -> None:
    """内容坏了说明无法识别持有者，只能拒绝，不能删。"""
    evaluation = evaluate_lock("{broken", is_pid_alive=lambda _pid: False)

    assert evaluation.state is LockState.UNREADABLE
    assert evaluation.record is None
    with pytest.raises(DeviceBusyError) as caught:
        ensure_may_acquire(evaluation)
    assert "cannot be identified" in str(caught.value)


def test_evaluate_never_calls_pid_check_for_unparseable_content() -> None:
    called = {"count": 0}

    def probe(_pid: int) -> bool:
        called["count"] += 1
        return True

    evaluate_lock("garbage", is_pid_alive=probe)
    assert called["count"] == 0


# ---------------------------------------------------------------------------
# 路径校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["", "/run/../etc/passwd", "run/lock", "/run/\x00x"])
def test_invalid_lock_paths(path: str) -> None:
    with pytest.raises(ConfigurationError):
        validate_lock_path(path)


def test_valid_lock_path_is_returned_unchanged() -> None:
    assert validate_lock_path(DEFAULT_LOCK_PATH) == DEFAULT_LOCK_PATH


# ---------------------------------------------------------------------------
# 设备落地
# ---------------------------------------------------------------------------


def test_acquire_writes_via_upload_not_shell_echo() -> None:
    """锁内容必须经文件上传写入，不能拼进 shell 命令。"""
    remote = FakeRemote()
    record = _record(task_id="task'; rm -rf /")
    _lock(remote).acquire(record)

    assert remote.writes, "lock must be written through the upload callback"
    path, payload = remote.writes[0]
    # 暂存文件放 /tmp：/run 属 root，SFTP 以普通用户写不进去。
    assert path.startswith("/tmp/")
    assert path.endswith(".tmp")
    assert payload == record.to_json()
    # 任何命令里都不出现锁内容
    assert not any(record.task_id in command for command in remote.commands)
    assert not any("printf" in command or "echo '" in command for command in remote.commands)
    # 暂存文件随后通过 shell noclobber 原子创建到正式路径，且不残留暂存文件
    assert DEFAULT_LOCK_PATH in remote.files
    assert not any(path.startswith("/tmp/") for path in remote.files)


def test_acquire_does_not_overwrite_a_lock_created_after_inspection() -> None:
    """检查后、写入前若锁突然出现，原子创建必须失败而不是覆盖。"""
    existing = _record(pid=99, task_id="racer").to_json()
    remote = FakeRemote()
    original_write_text = remote.write_text

    def racing_write_text(path: str, payload: str) -> None:
        original_write_text(path, payload)
        remote.files[DEFAULT_LOCK_PATH] = existing

    remote.write_text = racing_write_text  # type: ignore[method-assign]
    with pytest.raises(DeviceBusyError) as caught:
        _lock(remote).acquire(_record(pid=7, task_id="mine"))
    assert "appeared" in str(caught.value)
    assert remote.files[DEFAULT_LOCK_PATH] == existing
    assert not any(path.startswith("/tmp/") for path in remote.files)


def test_remove_stale_deletes_only_the_inspected_record() -> None:
    record = _record(pid=42, task_id="crashed")
    remote = FakeRemote(record.to_json())

    _lock(remote, alive=set()).remove_stale(record)

    assert DEFAULT_LOCK_PATH not in remote.files


def test_remove_stale_refuses_when_record_changed_or_held() -> None:
    expected = _record(pid=42, task_id="crashed")
    other = _record(pid=43, task_id="newer")
    remote = FakeRemote(other.to_json())
    with pytest.raises(DeviceBusyError) as changed:
        _lock(remote, alive=set()).remove_stale(expected)
    assert "content changed" in str(changed.value)
    assert DEFAULT_LOCK_PATH in remote.files

    remote = FakeRemote(expected.to_json())
    with pytest.raises(DeviceBusyError) as held:
        _lock(remote, alive={42}).remove_stale(expected)
    assert "expected STALE" in str(held.value)
    assert DEFAULT_LOCK_PATH in remote.files


def test_acquire_refuses_when_held() -> None:
    remote = FakeRemote(_record(pid=42).to_json())
    with pytest.raises(DeviceBusyError):
        _lock(remote, alive={42}).acquire(_record(pid=7))
    assert remote.writes == []


def test_acquire_refuses_when_stale() -> None:
    remote = FakeRemote(_record(pid=42, task_id="crashed").to_json())
    with pytest.raises(DeviceBusyError):
        _lock(remote, alive=set()).acquire(_record(pid=7))
    assert remote.writes == []


def test_release_removes_own_lock() -> None:
    record = _record(pid=7, task_id="mine")
    remote = FakeRemote(record.to_json())

    _lock(remote).release(record)

    assert DEFAULT_LOCK_PATH not in remote.files


def test_release_refuses_lock_owned_by_another_task() -> None:
    """锁已被他人接管时删除会误伤，必须拒绝。"""
    remote = FakeRemote(_record(pid=8, task_id="theirs").to_json())
    with pytest.raises(DeviceBusyError) as caught:
        _lock(remote).release(_record(pid=7, task_id="mine"))
    assert "another task" in str(caught.value)
    assert DEFAULT_LOCK_PATH in remote.files


def test_release_is_noop_when_lock_is_gone() -> None:
    remote = FakeRemote()
    _lock(remote).release(_record())  # 不抛异常
    assert remote.files == {}


def test_release_refuses_to_remove_unparseable_lock() -> None:
    """内容损坏时不删，避免误删别人的标记。"""
    remote = FakeRemote("{broken")
    _lock(remote).release(_record())
    assert DEFAULT_LOCK_PATH in remote.files


def test_oversized_lock_is_rejected() -> None:
    remote = FakeRemote("x" * (MAX_LOCK_BYTES + 1))
    with pytest.raises(DeviceBusyError) as caught:
        _lock(remote).inspect()
    assert "exceeds" in str(caught.value)


def test_inspect_reads_without_writing() -> None:
    record = _record(pid=11, task_id="running")
    remote = FakeRemote(record.to_json())

    evaluation = _lock(remote, alive={11}).inspect()

    assert evaluation.state is LockState.HELD
    assert remote.writes == []
    assert not any(command.startswith("rm ") for command in remote.commands)


def test_lock_path_is_exposed_for_logging() -> None:
    assert _lock(FakeRemote()).path == DEFAULT_LOCK_PATH


def test_evaluation_defaults_have_no_record_for_absent_lock() -> None:
    evaluation = LockEvaluation(state=LockState.ABSENT)
    assert evaluation.record is None
    assert evaluation.detail is None
