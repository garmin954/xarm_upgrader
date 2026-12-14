"""H6 设备锁真机联调（``docs/HARDWARE_TESTS.md``）。

用途：在维护窗口内验证 DG1000 设备锁的完整生命周期与保守处置策略：

* 初始 ``ABSENT`` → 加锁 → ``HELD`` → 释放 → ``ABSENT``；
* ``/tmp`` 暂存文件写入后被 ``mv``，不残留半截锁；
* 同一客户端再次加锁被阻断（``HELD``）；
* 不同 ``client_id`` 加锁被阻断（``FOREIGN``）；
* 伪造 ``STALE`` / ``FOREIGN`` / 损坏 JSON 时一律阻断，且**不自动删除**；
* 清理动作只删除本脚本自己创建或伪造的锁。

安全边界：

* 必须显式传 ``--allow-lock-write``，确认已获维护窗口授权；
* 连接后先检查初始锁，只要不是 ``ABSENT`` 就立即停止，不覆盖、不删除；
* 只写 ``/run/xarm_upgrade.lock`` 与 ``/tmp`` 暂存文件；
* 不升级、不上传固件、不执行安装命令、不重启；
* 结束时删除自己创建的锁；第三方或人工留下的锁永远不会被本脚本删除。

用法::

    # 配置写在脚本顶部；下面只列运行模式
    python scripts/hardware_lock_smoke.py --ip 192.168.1.76 --allow-lock-write
    python scripts/hardware_lock_smoke.py --ip 192.168.1.76 --allow-lock-write --json

退出码：``0`` 全部通过；``1`` 有检查失败；``2`` 配置、依赖或缺少授权参数。
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from xarm_upgrader.config.loader import load_config_text
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory, default_client_id
from xarm_upgrader.devices.lock import (
    DEFAULT_LOCK_PATH,
    STAGING_DIRECTORY,
    LockEvaluation,
    LockRecord,
    LockState,
    UpgradeLock,
    parse_lock,
)
from xarm_upgrader.domain.exceptions import DeviceBusyError, UpgradeError
from xarm_upgrader.probes.runner import Step
from xarm_upgrader.probes.runner import error_details as _error

#: 伪造 STALE 时使用的 PID；真实设备上不会存在这个进程。
_DEAD_PID = 999_999
#: 伪造 FOREIGN 记录时使用的客户端标识。
_FOREIGN_CLIENT_ID = "h6-foreign-client"

#: 脚本内置配置；修改目标版本、路径或超时时直接改这里。
INLINE_CONFIG = """
[common]
ip_file = ips.txt
items = firmware,studio,servo,end_io,safe,pwr
reboot_wait_s = 180
connect_timeout_s = 10
command_timeout_s = 60
retry = 1
flash_retry = 0
log_dir = log

[Paths]
package_root = packages
flash_tool_dir = tools

[Versions]
firmware_xarm = 2.8.2
studio_xarm = 2.8.2
servo_1305 = 5.0.19
end_io_1305 = 3.1.7
safe_mini = 5.6.15
pwr_mini = 5.6.11
"""

_SCRIPT_PATH = Path(__file__).resolve()
_PROJECT_ROOT = _SCRIPT_PATH.parents[1]


def _load_config() -> AppConfig:
    """加载脚本内置配置。"""
    return load_config_text(
        INLINE_CONFIG,
        source=_SCRIPT_PATH,
        project_root=_PROJECT_ROOT,
    )


class RemoteRun(Protocol):
    """执行一条远程命令并返回 stdout；非零退出码由实现抛异常。"""

    def __call__(self, command: str, sudo: bool = False) -> str: ...


class SessionLike(Protocol):
    """本脚本实际使用的会话子集。"""

    def connect(self, timeout_s: float) -> None: ...

    def close(self) -> None: ...

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> Any: ...

    def upload_file(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class LockOps:
    """锁操作的最小依赖集合，便于用内存假设备测试编排逻辑。"""

    path: str
    run: RemoteRun
    write_text: Callable[[str, str], None]
    is_pid_alive: Callable[[int], bool]

    def lock_for(self, client_id: str | None) -> UpgradeLock:
        """按指定客户端标识构造 ``UpgradeLock``。"""
        return UpgradeLock(
            path=self.path,
            run=lambda command: self.run(command, True),
            write_text=self.write_text,
            is_pid_alive=self.is_pid_alive,
            client_id=client_id,
        )

    def inspect(self, client_id: str | None) -> LockEvaluation:
        """读取并判定当前锁状态。"""
        return self.lock_for(client_id).inspect()

    def read_raw(self) -> str | None:
        """读取锁文件原文；不存在返回 ``None``。"""
        present = self.run(
            f"test -f {self.path} && echo present || echo absent",
            False,
        ).strip()
        if present.endswith("absent"):
            return None
        return self.run(f"cat {self.path}", True)

    def write_raw(self, payload: str, *, pid: int) -> None:
        """把任意内容写进锁文件；仅用于伪造 STALE / FOREIGN / UNREADABLE。"""
        staging = f"{STAGING_DIRECTORY}/{PurePosixPath(self.path).name}.h6-craft.{pid}.tmp"
        self.write_text(staging, payload)
        self.run(f"mv {staging} {self.path}", True)

    def remove(self) -> None:
        """删除锁文件；只允许清理本脚本自己写入的内容。"""
        self.run(f"rm -f {self.path}", True)

    def staging_exists(self, pid: int) -> bool:
        """检查正式加锁时的 ``/tmp`` 暂存文件是否仍然存在。"""
        staging = f"{STAGING_DIRECTORY}/{PurePosixPath(self.path).name}.{pid}.tmp"
        present = self.run(
            f"test -f {staging} && echo present || echo absent",
            False,
        ).strip()
        return present.endswith("present")

    @classmethod
    def from_session(
        cls,
        session: SessionLike,
        *,
        lock_path: str = DEFAULT_LOCK_PATH,
        timeout_s: float,
    ) -> LockOps:
        """用真实会话构造锁操作。"""

        def run(command: str, sudo: bool = False) -> str:
            result = session.execute_command(
                command,
                timeout_s=timeout_s,
                sudo=sudo,
            )
            if not result.succeeded:
                raise RuntimeError(
                    f"remote command failed with exit status {result.exit_status}: "
                    f"{result.stderr[:200]}"
                )
            return result.stdout

        def write_text(remote: str, payload: str) -> None:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                delete=False,
            ) as handle:
                handle.write(payload)
                local = Path(handle.name)
            try:
                session.upload_file(local, remote, timeout_s=timeout_s)
            finally:
                local.unlink(missing_ok=True)

        return cls(
            path=lock_path,
            run=run,
            write_text=write_text,
            is_pid_alive=_default_is_pid_alive,
        )


def run_checks(
    ops: LockOps,
    *,
    client_id: str,
    task_id: str,
    pid: int,
    started_at: str,
) -> list[Step]:
    """执行 H6 的全部锁检查；返回逐项结果。

    只在初始锁为 ``ABSENT`` 时写入。任何异常都会转成失败项，并尽力释放
    或清理本脚本自己写入的锁。
    """
    steps: list[Step] = []
    probe = ops.lock_for(client_id)
    initial = probe.inspect()
    steps.append(
        Step(
            "initial-lock-absent",
            initial.state is LockState.ABSENT,
            detail=initial.state.value,
        )
    )
    if initial.state is not LockState.ABSENT:
        # 不覆盖、不删除任何非本脚本创建的锁。
        return steps

    record = LockRecord(
        pid=pid,
        started_at=started_at,
        client_id=client_id,
        task_id=task_id,
    )
    acquired = False
    crafted = False
    try:
        probe.acquire(record)
        acquired = True
        held = probe.inspect()
        held_ok = (
            held.state is LockState.HELD
            and held.record is not None
            and held.record.pid == pid
            and held.record.task_id == task_id
        )
        steps.append(Step("acquire-and-held", held_ok, detail=held.state.value))
        steps.append(Step("staging-moved", not ops.staging_exists(pid), detail="no leftover"))

        steps.append(
            _expect_busy(
                "same-client-conflict",
                lambda: ops.lock_for(client_id).acquire(
                    LockRecord(
                        pid=pid,
                        started_at=started_at,
                        client_id=client_id,
                        task_id="h6-conflict",
                    )
                ),
            )
        )
        steps.append(
            _expect_busy(
                "foreign-conflict",
                lambda: ops.lock_for(_FOREIGN_CLIENT_ID).acquire(
                    LockRecord(
                        pid=pid,
                        started_at=started_at,
                        client_id=_FOREIGN_CLIENT_ID,
                        task_id="h6-foreign",
                    )
                ),
            )
        )

        current = parse_lock(ops.read_raw() or "")
        unchanged = (
            current is not None and current.task_id == task_id and current.client_id == client_id
        )
        steps.append(
            Step(
                "lock-unchanged-after-conflicts",
                unchanged,
                detail=None if current is None else current.task_id,
            )
        )

        probe.release(record)
        acquired = False
        steps.append(Step("release", probe.inspect().state is LockState.ABSENT))

        stale = LockRecord(
            pid=_DEAD_PID,
            started_at=started_at,
            client_id=client_id,
            task_id="h6-stale",
        )
        ops.write_raw(stale.to_json(), pid=pid)
        crafted = True
        stale_state = probe.inspect()
        steps.append(
            Step(
                "stale-detected",
                stale_state.state is LockState.STALE,
                detail=stale_state.state.value,
            )
        )
        steps.append(
            _expect_busy_and_present(
                "stale-not-auto-removed",
                lambda: probe.acquire(
                    LockRecord(
                        pid=_DEAD_PID,
                        started_at=started_at,
                        client_id=client_id,
                        task_id="h6-stale-2",
                    )
                ),
                ops,
            )
        )
        ops.remove()
        crafted = False
        steps.append(Step("stale-manual-cleanup", ops.read_raw() is None))

        foreign_record = LockRecord(
            pid=pid,
            started_at=started_at,
            client_id=_FOREIGN_CLIENT_ID,
            task_id="h6-foreign",
        )
        ops.write_raw(foreign_record.to_json(), pid=pid)
        crafted = True
        foreign_state = probe.inspect()
        steps.append(
            Step(
                "foreign-detected",
                foreign_state.state is LockState.FOREIGN,
                detail=foreign_state.state.value,
            )
        )
        steps.append(
            _expect_busy_and_present(
                "foreign-not-auto-removed",
                lambda: probe.acquire(
                    LockRecord(
                        pid=pid,
                        started_at=started_at,
                        client_id=client_id,
                        task_id="h6-own",
                    )
                ),
                ops,
            )
        )
        ops.remove()
        crafted = False
        steps.append(Step("foreign-manual-cleanup", ops.read_raw() is None))

        ops.write_raw("{not-json", pid=pid)
        crafted = True
        unreadable_state = probe.inspect()
        steps.append(
            Step(
                "unreadable-detected",
                unreadable_state.state is LockState.UNREADABLE,
                detail=unreadable_state.state.value,
            )
        )
        steps.append(
            _expect_busy_and_present(
                "unreadable-not-auto-removed",
                lambda: probe.acquire(
                    LockRecord(
                        pid=pid,
                        started_at=started_at,
                        client_id=client_id,
                        task_id="h6-own",
                    )
                ),
                ops,
            )
        )
        ops.remove()
        crafted = False
        steps.append(Step("unreadable-manual-cleanup", ops.read_raw() is None))

        steps.append(Step("final-lock-absent", ops.read_raw() is None))
    except Exception as exc:  # 诊断脚本：任何意外都要落成失败项，不吞掉状态
        steps.append(Step("unexpected-error", False, error=_error(exc)))
    finally:
        if acquired:
            try:
                probe.release(record)
            except Exception as exc:  # 清理失败必须可见，不能静默吞掉
                steps.append(Step("cleanup-release", False, error=_error(exc)))
        if crafted:
            try:
                ops.remove()
            except Exception as exc:  # 清理失败必须可见，不能静默吞掉
                steps.append(Step("cleanup-crafted-lock", False, error=_error(exc)))
    return steps


def _expect_busy(name: str, action: Callable[[], None]) -> Step:
    """期望 ``acquire`` 被 ``DeviceBusyError`` 阻断。"""
    try:
        action()
    except DeviceBusyError as exc:
        return Step(name, True, detail=exc.code.value)
    except Exception as exc:
        return Step(name, False, error=_error(exc))
    return Step(name, False, detail="acquire unexpectedly succeeded")


def _expect_busy_and_present(
    name: str,
    action: Callable[[], None],
    ops: LockOps,
) -> Step:
    """期望阻断，并确认锁文件没有被自动删除。"""
    try:
        action()
    except DeviceBusyError as exc:
        present = ops.read_raw() is not None
        return Step(
            name,
            present,
            detail=exc.code.value if present else "lock disappeared",
        )
    except Exception as exc:
        return Step(name, False, error=_error(exc))
    return Step(name, False, detail="acquire unexpectedly succeeded")


def probe(
    ip: str,
    config: AppConfig,
    *,
    session_factory: Any | None = None,
    ops_factory: Callable[[SessionLike], LockOps] | None = None,
    client_id: str | None = None,
    task_id: str | None = None,
    pid: int | None = None,
    started_at: str | None = None,
) -> dict[str, Any]:
    """连接设备、执行 H6 检查并返回可序列化报告。"""
    factory = session_factory or XArmControllerFactory()
    session: SessionLike = factory.open(ip, config=config)
    steps: list[Step] = []
    ops: LockOps | None = None
    final_lock_present: bool | None = None
    try:
        session.connect(config.common.connect_timeout_s)
        steps.append(Step("connect", True))
        resolved_client_id = client_id or default_client_id()
        resolved_task_id = task_id or f"h6-{uuid.uuid4().hex[:8]}"
        resolved_pid = os.getpid() if pid is None else pid
        resolved_started_at = started_at or _utc_now()
        if ops_factory is None:
            ops = LockOps.from_session(
                session,
                lock_path=DEFAULT_LOCK_PATH,
                timeout_s=config.common.command_timeout_s,
            )
        else:
            ops = ops_factory(session)
        steps.extend(
            run_checks(
                ops,
                client_id=resolved_client_id,
                task_id=resolved_task_id,
                pid=resolved_pid,
                started_at=resolved_started_at,
            )
        )
    except Exception as exc:  # 连接或依赖错误也要落成可读结果
        steps.append(Step("probe", False, error=_error(exc)))
    finally:
        if ops is not None:
            try:
                final_lock_present = ops.read_raw() is not None
            except Exception:
                final_lock_present = None
        try:
            session.close()
            steps.append(Step("close", True))
        except Exception as exc:
            steps.append(Step("close", False, error=_error(exc)))
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "lock_path": DEFAULT_LOCK_PATH,
        "writes_performed": ops is not None,
        "final_lock_present": final_lock_present,
        "steps": [step.as_dict() for step in steps],
    }


def exit_code(report: dict[str, Any]) -> int:
    """全部检查通过返回 0；依赖缺失返回 2；否则返回 1。"""
    for step in report["steps"]:
        error = step.get("error")
        if error is not None and error["code"] in {"ModuleNotFoundError", "ImportError"}:
            return 2
    return 0 if all(step["ok"] for step in report["steps"]) else 1


def _default_is_pid_alive(pid: int) -> bool:
    """在本机判断 PID 是否存活；与 ``devices/xarm_controller/session.py`` 语义一致。"""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _utc_now() -> str:
    """当前 UTC 时间（ISO 8601，秒精度）。"""
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _print_human(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"H6 设备锁联调：{report['ip']}")
    print(f"锁路径：{report['lock_path']}")
    print("=" * 72)
    for step in report["steps"]:
        marker = "OK  " if step["ok"] else "FAIL"
        print(f"[{marker}] {step['name']}")
        if step["detail"]:
            print(f"        {step['detail']}")
        if step["error"]:
            print(f"        [{step['error']['code']}] {step['error']['message']}")
    final = report["final_lock_present"]
    print("-" * 72)
    if final is None:
        print("最终锁状态：无法读取（连接失败或权限不足）")
    else:
        print(f"最终锁状态：{'存在' if final else '不存在'}")
    print("本脚本只操作锁文件与 /tmp 暂存；未升级、未上传固件、未重启。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="H6 设备锁真机联调；会写 /run/xarm_upgrade.lock。",
    )
    parser.add_argument("--ip", required=True, help="控制器 IP，例如 192.168.1.76")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    parser.add_argument(
        "--allow-lock-write",
        action="store_true",
        help="确认已获维护窗口授权，允许写设备锁文件；缺少此参数时拒绝执行",
    )
    args = parser.parse_args(argv)

    if not args.allow_lock_write:
        print(
            "error: refusing to write the device lock without --allow-lock-write; "
            "this script requires an approved maintenance window",
            file=sys.stderr,
        )
        return 2

    try:
        config = _load_config()
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return 2

    try:
        report = probe(args.ip, config)
    except ModuleNotFoundError as exc:
        print(f"error: 缺少依赖（例如 paramiko 或 xarm SDK）: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        _print_human(report)
    return exit_code(report)


if __name__ == "__main__":
    raise SystemExit(main())
