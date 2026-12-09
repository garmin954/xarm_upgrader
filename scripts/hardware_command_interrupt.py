"""H27 执行命令中网络中断（故障注入）。

用途：在真实控制器上验证命令执行阶段的中断/超时只产生可判定的
``RemoteCommandError``：

* ``timeout`` 用例：``sleep 30`` + 1s 超时，必须超时并返回
  ``REMOTE_COMMAND_FAILED``；
* ``drop`` 用例：``sleep 30`` + 5s 超时，执行 0.5s 后关闭底层 SSH 连接，
  必须返回稳定的 ``RemoteCommandError``，不能泄漏 paramiko 原始异常。

安全边界：

* 只执行只读/无副作用的 ``sleep`` 命令；
* 不获取设备锁、不上传、不安装、不烧写、不使能、不重启；
* 中断通过测试专用 ``CommandInterruptingTransport`` 的定时器关闭底层连接
  实现，不修改生产设备状态；
* 结束后用新的正常会话确认设备仍可连接、架构可读；
* 必须显式传 ``--allow-command-interrupt-test``。

用法::

    python scripts/hardware_command_interrupt.py --ip 192.168.1.76 \
        --allow-command-interrupt-test
    python scripts/hardware_command_interrupt.py --ip 192.168.1.76 \
        --allow-command-interrupt-test --json

退出码：``0`` 两个用例都可判定且设备仍可达；``1`` 任一检查失败；
``2`` 参数、配置、依赖或授权错误。
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any

from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.exceptions import RemoteCommandError, UpgradeError
from xarm_upgrader.exit_codes import ExitCode
from xarm_upgrader.infrastructure.ssh.paramiko_transport import ParamikoSshTransport

DEFAULT_IP = "192.168.1.76"
#: 无输出、长于两个用例超时的命令；关闭通道后残留进程自行退出。
PROBE_COMMAND = "sleep 30"

TIMEOUT_CASE_S = 1.0
DROP_CASE_TIMEOUT_S = 5.0
DROP_AFTER_S = 0.5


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


class CommandInterruptingTransport:
    """包装真实 SSH 传输；在指定命令执行期间关闭连接。"""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.drop_after_s: float | None = None
        self.drop_fired = False
        self.drop_error: str | None = None
        self.commands: list[str] = []

    def connect(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        timeout_s: float,
    ) -> None:
        """委托真实连接；不保存或记录密码。"""
        self._inner.connect(
            host=host,
            port=port,
            username=username,
            password=password,
            timeout_s=timeout_s,
        )

    def execute(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> Any:
        """执行命令；如果配置了 drop，按定时器关闭底层连接。"""
        self.commands.append(command)
        timer: threading.Timer | None = None
        if self.drop_after_s is not None and "sleep " in command:
            timer = threading.Timer(self.drop_after_s, self._drop)
            timer.daemon = True
            timer.start()
        try:
            return self._inner.execute(command, timeout_s=timeout_s, sudo=sudo)
        finally:
            if timer is not None:
                timer.cancel()

    def _drop(self) -> None:
        """关闭底层连接，模拟执行中网络中断。"""
        self.drop_fired = True
        try:
            self._inner.close()
        except Exception as exc:  # 关闭失败必须记录，不静默吞掉
            self.drop_error = f"{type(exc).__name__}: {exc}"

    def upload(self, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the H27 probe must not upload files")

    def close(self) -> None:
        self._inner.close()


def classify(exc: BaseException, *, elapsed_s: float, drop_fired: bool) -> dict[str, Any]:
    """把一次命令异常归类成 H27 报告字段。"""
    is_stable = isinstance(exc, RemoteCommandError)
    code = getattr(exc, "code", None)
    message = str(exc)
    timed_out = is_stable and ("timed out" in message or "cannot read remote output" in message)
    return {
        "exception": type(exc).__name__,
        "stable_remote_command_error": is_stable,
        "error_code": getattr(code, "value", None),
        "message": message,
        "elapsed_s": round(elapsed_s, 3),
        "drop_fired": drop_fired,
        "timed_out": timed_out,
        "determinable": is_stable and code is ErrorCode.REMOTE_COMMAND_FAILED,
    }


def _execute_case(
    session: Any,
    *,
    name: str,
    timeout_s: float,
    wrapper: CommandInterruptingTransport,
    drop_after_s: float | None,
) -> dict[str, Any]:
    """执行一个用例；返回异常归类或意外成功的结果。"""
    wrapper.drop_after_s = drop_after_s
    started = time.monotonic()
    try:
        result = session.execute_command(PROBE_COMMAND, timeout_s=timeout_s)
    except BaseException as exc:  # 诊断脚本需要记录原始异常类型
        elapsed = time.monotonic() - started
        outcome = classify(exc, elapsed_s=elapsed, drop_fired=wrapper.drop_fired)
        outcome["case"] = name
        return outcome
    finally:
        wrapper.drop_after_s = None
    elapsed = time.monotonic() - started
    return {
        "case": name,
        "unexpected_success": True,
        "exit_status": result.exit_status,
        "elapsed_s": round(elapsed, 3),
        "drop_fired": wrapper.drop_fired,
        "timed_out": False,
        "determinable": False,
    }


def probe(
    ip: str,
    config: AppConfig,
    *,
    factory: Any | None = None,
    transport_factory: Any | None = None,
) -> dict[str, Any]:
    """连接设备并执行 H27 两个用例；返回可序列化报告。"""
    normal_factory = factory or XArmControllerFactory()
    inner = (transport_factory or ParamikoSshTransport)()
    wrapper = CommandInterruptingTransport(inner)
    fault_factory = XArmControllerFactory(transport_factory=lambda: wrapper)
    fault = fault_factory.open(ip, config=config)
    steps: list[Step] = []
    cases: list[dict[str, Any]] = []
    reachable: dict[str, Any] | None = None

    try:
        steps.append(_step("connect", lambda: fault.connect(config.common.connect_timeout_s)))
        if not steps[-1].ok:
            return _report(ip, config, steps, cases, reachable)

        architecture = _step("read_architecture", fault.read_architecture)
        steps.append(architecture)
        if not architecture.ok or architecture.detail is not Architecture.AARCH64:
            steps.append(Step("architecture-supported", False, detail=architecture.detail))
            return _report(ip, config, steps, cases, reachable)
        steps.append(Step("architecture-supported", True, detail=Architecture.AARCH64.value))

        steps.append(_step("read_identity", fault.read_identity))
        if not steps[-1].ok:
            return _report(ip, config, steps, cases, reachable)

        timeout_case = _execute_case(
            fault,
            name="timeout",
            timeout_s=TIMEOUT_CASE_S,
            wrapper=wrapper,
            drop_after_s=None,
        )
        cases.append(timeout_case)
        steps.append(
            Step(
                "timeout-case",
                bool(timeout_case["determinable"]) and bool(timeout_case["timed_out"]),
                detail=timeout_case,
            )
        )

        drop_case = _execute_case(
            fault,
            name="drop",
            timeout_s=DROP_CASE_TIMEOUT_S,
            wrapper=wrapper,
            drop_after_s=DROP_AFTER_S,
        )
        cases.append(drop_case)
        steps.append(
            Step(
                "drop-case",
                bool(drop_case["determinable"]) and bool(drop_case["drop_fired"]),
                detail=drop_case,
            )
        )
    except Exception as exc:  # 诊断脚本：意外必须落成失败项
        steps.append(Step("probe", False, error=_error(exc)))
    finally:
        try:
            fault.close()
        except Exception as exc:
            steps.append(Step("close-fault-session", False, error=_error(exc)))
        reachable = _check_reachable(ip, config, normal_factory)
        steps.append(
            Step(
                "device-reachable-after",
                bool(reachable.get("connected")) and reachable.get("architecture") == "aarch64",
                detail=reachable,
            )
        )
    return _report(ip, config, steps, cases, reachable)


def _check_reachable(ip: str, config: AppConfig, factory: Any) -> dict[str, Any]:
    """用新会话确认设备仍可连接、架构可读；不做任何写操作。"""
    session = factory.open(ip, config=config)
    outcome: dict[str, Any] = {"connected": False, "architecture": None}
    try:
        session.connect(config.common.connect_timeout_s)
        outcome["connected"] = True
        outcome["architecture"] = getattr(session.read_architecture(), "value", None)
    except Exception as exc:
        outcome["error"] = _error(exc)
    finally:
        try:
            session.close()
        except Exception as exc:
            outcome["close_error"] = _error(exc)
    return outcome


def _step(name: str, action: Any) -> Step:
    try:
        return Step(name, True, detail=action())
    except Exception as exc:
        return Step(name, False, error=_error(exc))


def _error(exc: BaseException) -> dict[str, str]:
    code = getattr(exc, "code", None)
    value = getattr(code, "value", type(exc).__name__)
    return {"code": str(value), "message": str(exc)}


def _report(
    ip: str,
    config: AppConfig,
    steps: list[Step],
    cases: list[dict[str, Any]],
    reachable: dict[str, Any] | None,
) -> dict[str, Any]:
    checks = {
        "timeout_determinable": bool(
            len(cases) >= 1 and cases[0].get("determinable") and cases[0].get("timed_out")
        ),
        "drop_determinable": bool(
            len(cases) >= 2 and cases[1].get("determinable") and cases[1].get("drop_fired")
        ),
        "device_reachable_after": bool(
            reachable and reachable.get("connected") and reachable.get("architecture") == "aarch64"
        ),
        "no_writes": True,
    }
    checks["succeeded"] = all(checks.values())
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "command": PROBE_COMMAND,
        "cases": cases,
        "checks": checks,
        "writes_performed": False,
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
    print(f"H27 执行命令中网络中断注入：{report['ip']}")
    print("=" * 72)
    for step in report["steps"]:
        marker = "OK  " if step["ok"] else "FAIL"
        print(f"[{marker}] {step['name']}")
        if step["error"]:
            print(f"        [{step['error']['code']}] {step['error']['message']}")
    for case in report["cases"]:
        print("-" * 72)
        print(f"用例 {case['case']}：")
        if case.get("unexpected_success"):
            print(f"  意外成功，exit={case.get('exit_status')}")
            continue
        print(f"  异常={case['exception']} code={case['error_code']}")
        print(f"  elapsed={case['elapsed_s']}s drop_fired={case['drop_fired']}")
        print(f"  timed_out={case['timed_out']} determinable={case['determinable']}")
        print(f"  message={case['message']}")
    print("-" * 72)
    for name, ok in report["checks"].items():
        print(f"[{'OK  ' if ok else 'FAIL'}] {name}")
    print("只执行 sleep，未写设备、未重启。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="H27 执行命令中网络中断；只执行 sleep，不写设备。",
    )
    parser.add_argument("--ip", default=DEFAULT_IP, help=f"控制器 IP（默认 {DEFAULT_IP}）")
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help=f"配置文件（默认 {DEFAULT_CONFIG_PATH}）",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    parser.add_argument(
        "--allow-command-interrupt-test",
        action="store_true",
        help="确认允许在真实设备上注入命令执行中断；缺少时拒绝执行",
    )
    args = parser.parse_args(argv)

    if not args.allow_command_interrupt_test:
        print(
            "error: refusing to inject a command interruption without "
            "--allow-command-interrupt-test",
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
