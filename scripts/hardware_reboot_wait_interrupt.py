"""H28 重启等待中网络中断（故障注入）。

用途：在真实控制器上验证一次整机重启后、等待设备恢复期间，如果客户端
网络中断，工具只把设备记为失败，**不会重复下发重启命令**。

执行流程：

1. 连接设备，校验架构（``aarch64``）、读取身份，并确认全部关节断使能；
2. 读取重启前的 ``boot_id``、journal 启动列表和 ``auth.log`` 中的重启命令数；
3. 通过 ``RebootWaitInterruptingSession`` 下发**一次**真实的 ``sudo reboot``；
4. 等待阶段注入客户端网络中断：``wait_until_ready()`` 在
   ``injected_drop_after_s`` 后抛 ``ConnectionError``，``RebootService``
   只能得到“设备没回来”的失败结果；
5. 不重发重启，独立等待设备自行恢复；恢复后用**新会话**读取 ``boot_id``
   与 journal 启动列表，确认只有一次新启动，并用 ``auth.log`` 统计重启命令
   恰好增加一条。

安全边界：

* 必须显式传 ``--allow-reboot-wait-interrupt``；
* 重启前必须完成架构、身份与断使能检查；任一不满足即拒绝重启；
* 只发送一次 ``sudo reboot``，不升级、不上传、不烧写、不使能、不运动；
* 网络中断只在客户端模拟，不修改设备网络配置；
* 设备恢复后只执行只读命令（``cat``、``journalctl``、``grep``）。

用法::

    python scripts/hardware_reboot_wait_interrupt.py --ip 192.168.1.76 \
        --allow-reboot-wait-interrupt
    python scripts/hardware_reboot_wait_interrupt.py --ip 192.168.1.76 \
        --allow-reboot-wait-interrupt --json

退出码：``0`` 全部判据通过；``1`` 任一检查失败；``2`` 参数、配置、依赖或授权错误。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, is_dataclass
from typing import Any

from xarm_upgrader.application.reboot_service import RebootService
from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.devices.xarm_controller.session import BOOT_ID_COMMAND
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.exceptions import ConnectionError as DeviceConnectionError
from xarm_upgrader.domain.exceptions import DeviceReadError, UpgradeError
from xarm_upgrader.exit_codes import ExitCode
from xarm_upgrader.infrastructure.network.reconnect import tcp_port_open

DEFAULT_IP = "192.168.1.76"
#: 重启命令发出后多久注入客户端网络中断。
INJECTED_DROP_AFTER_S = 0.5
#: SSH 端口典型值；用于确认设备确实进入了重启。
SSH_PORT = 22
#: 等待 SSH 端口关闭（证明重启已开始）的时限。
SHUTDOWN_TIMEOUT_S = 30.0
#: 等待设备自行恢复的时限。
RECOVERY_TIMEOUT_S = 240.0
#: 单次恢复尝试的时限；失败后换新会话重试。
RECOVERY_ATTEMPT_S = 60.0
#: 两次恢复尝试之间的间隔。
RECOVERY_RETRY_INTERVAL_S = 5.0
#: 轮询 SSH 端口是否关闭的间隔。
SHUTDOWN_POLL_INTERVAL_S = 1.0
#: 等待 SDK rich 状态上报到达的时限。
MOTOR_STATE_TIMEOUT_S = 10.0
#: 轮询电机使能状态的间隔。
MOTOR_STATE_POLL_INTERVAL_S = 0.5

JOURNAL_LIST_BOOTS_COMMAND = "journalctl --list-boots --no-pager 2>/dev/null"
AUTH_LOG_REBOOT_COUNT_COMMAND = (
    "grep -hE 'COMMAND=.*(reboot|shutdown)' "
    "/var/log/auth.log /var/log/auth.log.1 2>/dev/null | wc -l"
)
_BOOT_ID_RE = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True, slots=True)
class Step:
    """一项探针检查的结果。"""

    name: str
    ok: bool
    detail: Any = None
    error: dict[str, str] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "detail": self.detail,
            "error": self.error,
        }


class RebootWaitInterruptingSession:
    """包装真实会话；重启后等待阶段注入客户端网络中断。

    ``reboot()`` 原样转发，保证设备收到真实的 ``sudo reboot``；只有
    ``wait_until_ready()`` 被替换成“等一小会儿后抛连接错误”，模拟客户端
    在等待期间失去网络。其它属性全部委托给真实会话。
    """

    def __init__(
        self,
        inner: Any,
        *,
        drop_after_s: float = INJECTED_DROP_AFTER_S,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._inner = inner
        self._drop_after_s = drop_after_s
        self._sleep = sleep
        self.reboot_calls = 0
        self.wait_calls: list[float] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def reboot(self) -> None:
        """只计数并转发；真实重启异常照常向上抛。"""
        self.reboot_calls += 1
        self._inner.reboot()

    def wait_until_ready(self, timeout_s: float) -> bool:
        """在注入延迟后抛连接错误，模拟等待期间网络中断。"""
        self.wait_calls.append(timeout_s)
        self._sleep(self._drop_after_s)
        raise DeviceConnectionError(
            "injected: the client lost network access while waiting for the reboot",
            stage="reboot-wait",
        )


def evaluate_result(
    *,
    before_boot_id: str | None,
    after_boot_id: str | None,
    before_boot_ids: list[str] | None,
    after_boot_ids: list[str] | None,
    auth_before: int | None,
    auth_after: int | None,
    outcome: dict[str, Any] | None,
    reboot_calls: int,
    wait_calls: int,
    controller_went_down: bool,
    recovery_ready: bool,
) -> dict[str, Any]:
    """按 H28 判据评估一次注入结果。

    重启次数以 journal 启动列表为准：它是内核启动的直接记录。``auth.log``
    只作后备——设备关机时 rsyslog 可能来不及把 ``sudo reboot`` 落盘，实机
    已观察到重启后该条记录缺失，因此不能用它否定一次真实重启。

    ``None`` 表示该证据源不可用；至少要有一个证据源可用。
    """
    wait_failed = bool(
        outcome is not None and outcome.get("attempted") and not outcome.get("ready")
    )
    new_boots = None
    if before_boot_ids is not None and after_boot_ids is not None:
        new_boots = len(set(after_boot_ids) - set(before_boot_ids))
    auth_delta = None
    if auth_before is not None and auth_after is not None:
        auth_delta = auth_after - auth_before
    journal_available = new_boots is not None
    auth_available = auth_delta is not None
    if journal_available:
        exactly_one_reboot = new_boots == 1
    elif auth_available:
        exactly_one_reboot = auth_delta == 1
    else:
        exactly_one_reboot = False
    boot_changed = bool(before_boot_id and after_boot_id and before_boot_id != after_boot_id)
    checks: dict[str, Any] = {
        "reboot_wait_failed": wait_failed,
        "reboot_command_sent_once": reboot_calls == 1,
        "wait_called_once": wait_calls == 1,
        "controller_went_down": controller_went_down,
        "controller_recovered": recovery_ready,
        "boot_id_changed": boot_changed,
        "device_reported_one_new_boot": new_boots == 1 if journal_available else None,
        "reboot_count_source_available": journal_available or auth_available,
        "exactly_one_reboot": exactly_one_reboot,
    }
    checks["succeeded"] = all(
        (
            wait_failed,
            reboot_calls == 1,
            wait_calls == 1,
            controller_went_down,
            recovery_ready,
            boot_changed,
            exactly_one_reboot,
            journal_available or auth_available,
        )
    )
    return checks


def _step(name: str, action: Callable[[], Any]) -> Step:
    try:
        return Step(name, True, detail=action())
    except Exception as exc:
        return Step(name, False, error=_error(exc))


def _error(exc: BaseException) -> dict[str, str]:
    code = getattr(exc, "code", None)
    value = getattr(code, "value", type(exc).__name__)
    return {"code": str(value), "message": str(exc)}


def _serialize(value: Any) -> Any:
    """把 DeviceInfo 等 dataclass 转成可 JSON 序列化的结构。"""
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    return value


def _read_boot_id(session: Any, timeout_s: float) -> str | None:
    """读取内核 ``boot_id``；失败返回 ``None``。"""
    result = session.execute_command(BOOT_ID_COMMAND, timeout_s=timeout_s)
    if not result.succeeded:
        return None
    value = result.stdout.strip()
    return value or None


def _list_boot_ids(session: Any, timeout_s: float) -> list[str] | None:
    """读取 journal 启动列表；不可用时返回 ``None``。

    先尝试普通用户权限，失败再尝试 sudo；两者都不行表示该证据源不可用。
    """
    for sudo in (False, True):
        result = session.execute_command(
            JOURNAL_LIST_BOOTS_COMMAND,
            timeout_s=timeout_s,
            sudo=sudo,
        )
        ids: list[str] = []
        for line in result.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2 and _BOOT_ID_RE.match(parts[1]):
                ids.append(parts[1])
        if ids:
            return ids
    return None


def _auth_reboot_count(session: Any, timeout_s: float) -> int | None:
    """统计 ``auth.log`` 中 sudo 重启/关机命令条数；不可用时返回 ``None``。"""
    result = session.execute_command(
        AUTH_LOG_REBOOT_COUNT_COMMAND,
        timeout_s=timeout_s,
        sudo=True,
    )
    text = result.stdout.strip()
    return int(text) if text.isdigit() else None


def _read_motor_states(
    session: Any,
    *,
    timeout_s: float = MOTOR_STATE_TIMEOUT_S,
    poll_interval_s: float = MOTOR_STATE_POLL_INTERVAL_S,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[bool, ...]:
    """等待 SDK rich 状态上报到达后再读取使能状态。

    SDK 刚连接时 ``motor_enable_states`` 可能仍是 ``-1``（上报尚未到达）。
    这属于“未知”，不能当成断使能；短暂轮询后再读，超时仍失败才拒绝。
    """
    deadline = clock() + timeout_s
    last_error: BaseException | None = None
    while True:
        try:
            states = session.read_motor_enable_states()
        except Exception as exc:
            last_error = exc
        else:
            if states:
                return tuple(states)
            last_error = DeviceReadError("motor enable states are empty", stage="sdk")
        if clock() >= deadline:
            assert last_error is not None
            raise last_error
        sleep(poll_interval_s)


def _wait_for_shutdown(
    ip: str,
    *,
    timeout_s: float,
    port_probe: Callable[..., bool],
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    poll_interval_s: float = SHUTDOWN_POLL_INTERVAL_S,
) -> tuple[bool, int, float]:
    """轮询 SSH 端口直到关闭，证明设备确实进入了重启。"""
    started = clock()
    attempts = 0
    while clock() - started < timeout_s:
        attempts += 1
        if not port_probe(ip, SSH_PORT, timeout_s=min(3.0, timeout_s)):
            return True, attempts, clock() - started
        sleep(poll_interval_s)
    return False, attempts, clock() - started


def _recover(
    ip: str,
    config: AppConfig,
    factory: Any,
    *,
    timeout_s: float,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """用新会话等待设备恢复，并读取重启后的只读证据。

    端口探测通过后，SSH/SDK 仍可能尚未稳定（实机出现过 ``Timeout opening
    channel``）。在总时限内换新会话重试，不能因为一次过早的连接失败就
    判定设备没回来。
    """
    deadline = clock() + timeout_s
    timeout = config.common.command_timeout_s
    outcome: dict[str, Any] = {
        "ready": False,
        "connected": False,
        "boot_id": None,
        "boot_ids": None,
        "auth_reboot_count": None,
        "architecture": None,
        "identity": None,
        "attempts": 0,
        "attempt_errors": [],
    }
    while True:
        remaining = deadline - clock()
        if remaining <= 0:
            outcome["error"] = {
                "code": "RecoveryTimeout",
                "message": f"the controller did not recover within {timeout_s:g}s",
            }
            return outcome
        outcome["attempts"] += 1
        session = factory.open(ip, config=config)
        try:
            outcome["ready"] = bool(session.wait_until_ready(min(remaining, RECOVERY_ATTEMPT_S)))
            if outcome["ready"]:
                outcome["connected"] = True
                outcome["boot_id"] = _read_boot_id(session, min(10.0, timeout))
                outcome["boot_ids"] = _list_boot_ids(session, min(20.0, timeout))
                outcome["auth_reboot_count"] = _auth_reboot_count(session, min(20.0, timeout))
                try:
                    outcome["architecture"] = session.read_architecture().value
                except Exception as exc:
                    outcome["architecture_error"] = _error(exc)
                try:
                    outcome["identity"] = _serialize(session.read_identity())
                except Exception as exc:
                    outcome["identity_error"] = _error(exc)
                return outcome
            outcome["attempt_errors"].append("wait_until_ready returned False")
        except Exception as exc:  # 诊断脚本：单次恢复尝试失败要记录并重试
            outcome["attempt_errors"].append(_error(exc))
        finally:
            try:
                session.close()
            except Exception as exc:
                outcome["close_error"] = _error(exc)
        sleep(min(RECOVERY_RETRY_INTERVAL_S, max(0.0, deadline - clock())))


def probe(
    ip: str,
    config: AppConfig,
    *,
    factory: Any | None = None,
    reboot_service: Any | None = None,
    port_probe: Callable[..., bool] | None = None,
    injection_sleep: Callable[[float], None] = time.sleep,
    shutdown_timeout_s: float = SHUTDOWN_TIMEOUT_S,
    recovery_timeout_s: float = RECOVERY_TIMEOUT_S,
) -> dict[str, Any]:
    """执行一次 H28 注入并返回可序列化报告。"""
    factory = factory or XArmControllerFactory()
    port_probe = port_probe or tcp_port_open
    service = reboot_service or RebootService()
    steps: list[Step] = []
    before: dict[str, Any] = {}
    outcome_dict: dict[str, Any] | None = None
    recovery: dict[str, Any] = {}
    shutdown: dict[str, Any] = {"confirmed": False, "attempts": 0, "waited_s": 0.0}
    proxy: RebootWaitInterruptingSession | None = None
    session = factory.open(ip, config=config)
    timeout = config.common.command_timeout_s

    try:
        steps.append(_step("connect", lambda: session.connect(config.common.connect_timeout_s)))
        if not steps[-1].ok:
            return _report(ip, config, steps, before, outcome_dict, recovery, shutdown, None)

        architecture = _step("read-architecture", session.read_architecture)
        steps.append(architecture)
        if not architecture.ok:
            return _report(ip, config, steps, before, outcome_dict, recovery, shutdown, None)
        if architecture.detail is not Architecture.AARCH64:
            steps.append(Step("architecture-supported", False, detail=architecture.detail))
            return _report(ip, config, steps, before, outcome_dict, recovery, shutdown, None)
        steps.append(Step("architecture-supported", True, detail=Architecture.AARCH64.value))

        identity = _step("read-identity", lambda: _serialize(session.read_identity()))
        steps.append(identity)
        if not identity.ok:
            return _report(ip, config, steps, before, outcome_dict, recovery, shutdown, None)

        states = _step("read-motor-enable-states", lambda: _read_motor_states(session))
        steps.append(states)
        motors_disabled = bool(states.ok and states.detail and all(not s for s in states.detail))
        steps.append(
            Step(
                "motors-disabled",
                motors_disabled,
                detail=None if not states.ok else list(states.detail),
            )
        )
        if not motors_disabled:
            return _report(ip, config, steps, before, outcome_dict, recovery, shutdown, None)

        before["boot_id"] = _read_boot_id(session, min(10.0, timeout))
        before["boot_ids"] = _list_boot_ids(session, min(20.0, timeout))
        before["auth_reboot_count"] = _auth_reboot_count(session, min(20.0, timeout))
        steps.append(
            Step(
                "read-pre-reboot-evidence",
                bool(before["boot_id"]),
                detail={
                    "boot_id": before["boot_id"],
                    "boot_count": None if before["boot_ids"] is None else len(before["boot_ids"]),
                    "auth_reboot_count": before["auth_reboot_count"],
                },
            )
        )
        if not before["boot_id"]:
            return _report(ip, config, steps, before, outcome_dict, recovery, shutdown, None)

        proxy = RebootWaitInterruptingSession(session, sleep=injection_sleep)
        outcome = service.reboot_once_and_wait(
            proxy,
            timeout_s=config.common.reboot_wait_s,
        )
        outcome_dict = {
            "attempted": outcome.attempted,
            "ready": outcome.ready,
            "succeeded": outcome.succeeded,
            "waited_s": round(outcome.waited_s, 3),
            "connection_dropped": outcome.connection_dropped,
            "reason": outcome.reason,
            "reboot_calls": proxy.reboot_calls,
            "wait_calls": len(proxy.wait_calls),
        }
        steps.append(
            Step(
                "reboot-wait-failed-as-expected",
                outcome.attempted and not outcome.ready,
                detail=outcome_dict,
            )
        )
        steps.append(
            Step(
                "reboot-command-sent-once",
                proxy.reboot_calls == 1,
                detail={"reboot_calls": proxy.reboot_calls},
            )
        )
    except Exception as exc:  # 诊断脚本：意外必须落成失败项
        steps.append(Step("probe", False, error=_error(exc)))
    finally:
        try:
            session.close()
        except Exception as exc:
            steps.append(Step("close-injected-session", False, error=_error(exc)))

    shutdown_confirmed, attempts, waited_s = _wait_for_shutdown(
        ip,
        timeout_s=shutdown_timeout_s,
        port_probe=port_probe,
    )
    shutdown = {
        "confirmed": shutdown_confirmed,
        "attempts": attempts,
        "waited_s": round(waited_s, 3),
    }
    steps.append(Step("controller-went-down", shutdown_confirmed, detail=shutdown))

    if shutdown_confirmed:
        recovery = _recover(ip, config, factory, timeout_s=recovery_timeout_s)
        steps.append(
            Step(
                "controller-recovered",
                bool(recovery.get("ready")),
                detail={
                    "ready": recovery.get("ready"),
                    "attempts": recovery.get("attempts"),
                    "attempt_errors": recovery.get("attempt_errors"),
                    "boot_id": recovery.get("boot_id"),
                    "architecture": recovery.get("architecture"),
                    "error": recovery.get("error"),
                },
            )
        )

    return _report(ip, config, steps, before, outcome_dict, recovery, shutdown, proxy)


def _report(
    ip: str,
    config: AppConfig,
    steps: list[Step],
    before: dict[str, Any],
    outcome: dict[str, Any] | None,
    recovery: dict[str, Any],
    shutdown: dict[str, Any],
    proxy: RebootWaitInterruptingSession | None,
) -> dict[str, Any]:
    checks = evaluate_result(
        before_boot_id=before.get("boot_id"),
        after_boot_id=recovery.get("boot_id"),
        before_boot_ids=before.get("boot_ids"),
        after_boot_ids=recovery.get("boot_ids"),
        auth_before=before.get("auth_reboot_count"),
        auth_after=recovery.get("auth_reboot_count"),
        outcome=outcome,
        reboot_calls=0 if proxy is None else proxy.reboot_calls,
        wait_calls=0 if proxy is None else len(proxy.wait_calls),
        controller_went_down=bool(shutdown.get("confirmed")),
        recovery_ready=bool(recovery.get("ready")),
    )
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "before": {
            "boot_id": before.get("boot_id"),
            "boot_count": None if before.get("boot_ids") is None else len(before["boot_ids"]),
            "auth_reboot_count": before.get("auth_reboot_count"),
        },
        "outcome": outcome,
        "shutdown": shutdown,
        "recovery": recovery,
        "checks": checks,
        "writes_performed": ["sudo reboot"],
        "steps": [step.as_dict() for step in steps],
    }


def exit_code(report: dict[str, Any]) -> int:
    """全部检查通过返回 0；依赖/导入错误返回 2；否则返回 1。"""
    for step in report["steps"]:
        error = step.get("error")
        if error is not None and error["code"] in {"ModuleNotFoundError", "ImportError"}:
            return int(ExitCode.CONFIGURATION_ERROR)
    okay = bool(report["checks"].get("succeeded")) and all(step["ok"] for step in report["steps"])
    return int(ExitCode.SUCCESS) if okay else int(ExitCode.FAILURE)


def _print_human(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"H28 重启等待中网络中断注入：{report['ip']}")
    print("=" * 72)
    for step in report["steps"]:
        marker = "OK  " if step["ok"] else "FAIL"
        print(f"[{marker}] {step['name']}")
        if step["error"]:
            print(f"        [{step['error']['code']}] {step['error']['message']}")
        elif step["name"] in {
            "reboot-wait-failed-as-expected",
            "controller-went-down",
            "controller-recovered",
        }:
            print(f"        {json.dumps(step['detail'], ensure_ascii=False, default=str)}")
    print("-" * 72)
    for name, ok in report["checks"].items():
        if ok is None:
            print(f"[SKIP] {name}（证据源不可用）")
        else:
            print(f"[{'OK  ' if ok else 'FAIL'}] {name}")
    print("只下发一次 sudo reboot；不升级、不上传、不烧写、不使能。")
    if report["outcome"]:
        print(f"重启等待结果：{report['outcome']['reason']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="H28 重启等待中网络中断；会真实重启一次控制器。",
    )
    parser.add_argument("--ip", default=DEFAULT_IP, help=f"控制器 IP（默认 {DEFAULT_IP}）")
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help=f"配置文件（默认 {DEFAULT_CONFIG_PATH}）",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    parser.add_argument(
        "--allow-reboot-wait-interrupt",
        action="store_true",
        help="确认允许真实重启控制器并在等待阶段注入网络中断；缺少时拒绝执行",
    )
    args = parser.parse_args(argv)

    if not args.allow_reboot_wait_interrupt:
        print(
            "error: refusing to reboot the controller without --allow-reboot-wait-interrupt",
            file=sys.stderr,
        )
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        config = load_config(args.config)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        report = probe(args.ip, config)
    except ModuleNotFoundError as exc:
        print(f"error: 缺少依赖（例如 paramiko 或 xarm SDK）: {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        _print_human(report)
    return exit_code(report)


if __name__ == "__main__":
    raise SystemExit(main())
