"""H25 板号范围探针（只读）。

用途：在真实控制器上验证 ``ControllerFlashTool`` 对板号 8（FT）与 12
（基板）的拒绝发生在任何上传或命令之前。

安全边界：

* 只读连接，读取架构与身份；不获取设备锁；
* 用 ``NoIoSession`` 代理包住真实会话：一旦 ``ControllerFlashTool`` 试图
  执行命令、上传文件或读取电机状态，代理立即抛错，**不会触达设备**；
* 本地临时文件只用于构造 ``Package``；不修改设备文件；
* 不烧写、不使能、不重启；
* 必须显式传 ``--allow-scope-probe``。

用法::

    python scripts/hardware_board_scope_probe.py --ip 192.168.1.76 \
        --allow-scope-probe
    python scripts/hardware_board_scope_probe.py --ip 192.168.1.76 \
        --allow-scope-probe --json

退出码：``0`` 所有板号均被拒绝且零远端 I/O；``1`` 连接/读取失败或拒绝
行为不符合预期；``2`` 参数、配置、依赖或缺少授权参数。
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import UpgradeError
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.exit_codes import ExitCode
from xarm_upgrader.upgrades.drivers.flash_tool import (
    BoardRequest,
    ControllerFlashTool,
)

#: 缺省测试台；与其它 H 项脚本一致。
DEFAULT_IP = "192.168.1.76"
#: 板号 8（FT）与 12（基板）不在现行生产范围。
OUT_OF_SCOPE_BOARD_IDS = (8, 12)
#: 板号 1 用于验证“混合列表中先拒绝，而不是先烧写合法板”。
IN_SCOPE_BOARD_ID = 1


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


class NoIoSession:
    """阻断所有远端 I/O；用于证明拒绝发生在任何命令/上传之前。"""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.commands: list[str] = []
        self.uploads: list[tuple[str, str]] = []
        self.motor_reads = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> Any:
        del timeout_s, sudo
        self.commands.append(command)
        raise RuntimeError(f"unexpected remote command during board-scope probe: {command}")

    def upload_file(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
    ) -> None:
        del timeout_s
        self.uploads.append((str(local_path), remote_path))
        raise RuntimeError(
            f"unexpected upload during board-scope probe: {local_path} -> {remote_path}"
        )

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        self.motor_reads += 1
        raise RuntimeError("unexpected motor-enable read during board-scope probe")


class FakeCancellation:
    """探针没有取消语义，只满足上下文协议。"""

    @property
    def is_cancelled(self) -> bool:
        return False

    def raise_if_cancelled(self, stage: str) -> None:
        del stage


def run_cases(
    device: DeviceInfo,
    *,
    timeout_s: float,
    package_path: Path,
) -> list[dict[str, Any]]:
    """对 8、12 与混合列表逐一调用生产 ``ControllerFlashTool``。"""
    package = Package(
        item=UpgradeItemType.SERVO,
        version=Version.parse("0.0.0"),
        path=package_path,
    )
    context = UpgradeContext(
        device=device,
        versions=DeviceVersions(),
        target_version=Version.parse("0.0.0"),
        package_root=package_path.parent,
        flash_tool_dir=package_path.parent,
        command_timeout_s=timeout_s,
        transfer_timeout_s=timeout_s,
        flash_retry=0,
        cancellation=FakeCancellation(),
    )
    tool = ControllerFlashTool()
    cases: list[dict[str, Any]] = []
    for board_ids in (
        (OUT_OF_SCOPE_BOARD_IDS[0],),
        (OUT_OF_SCOPE_BOARD_IDS[1],),
        (IN_SCOPE_BOARD_ID, OUT_OF_SCOPE_BOARD_IDS[0]),
    ):
        blocker = NoIoSession(inner=object())
        session = tool.flash(
            blocker,
            context,
            [BoardRequest(board_id=board_id, package=package) for board_id in board_ids],
        )
        reason = session.reason or ""
        rejected = (
            session.failure_step == "check_boards"
            and session.error_code is ErrorCode.FLASH_PROTOCOL_FAILED
            and session.boards == ()
            and "unsupported board ids" in reason
        )
        cases.append(
            {
                "board_ids": list(board_ids),
                "rejected": rejected,
                "failure_step": session.failure_step,
                "error_code": None if session.error_code is None else session.error_code.value,
                "reason": reason,
                "boards_executed": len(session.boards),
                "remote_commands": list(blocker.commands),
                "uploads": [list(pair) for pair in blocker.uploads],
                "motor_enable_reads": blocker.motor_reads,
                "no_remote_io": not blocker.commands
                and not blocker.uploads
                and blocker.motor_reads == 0,
            }
        )
    return cases


def probe(
    ip: str,
    config: AppConfig,
    *,
    session_factory: Any | None = None,
) -> dict[str, Any]:
    """连接设备并执行 H25 检查；返回可序列化报告。"""
    factory = session_factory or XArmControllerFactory()
    session = factory.open(ip, config=config)
    steps: list[Step] = []
    reading: dict[str, Any] = {"architecture": None, "identity": None}
    cases: list[dict[str, Any]] = []
    package_path: Path | None = None

    try:
        steps.append(_run_step("connect", lambda: session.connect(config.common.connect_timeout_s)))
        if not steps[-1].ok:
            return _report(ip, config, steps, reading, cases)

        architecture = _run_step("read_architecture", session.read_architecture)
        steps.append(architecture)
        if architecture.ok:
            reading["architecture"] = _enum_value(architecture.detail)
        if not architecture.ok or architecture.detail is not Architecture.AARCH64:
            steps.append(
                Step(
                    "architecture-supported",
                    False,
                    detail=_enum_value(architecture.detail),
                )
            )
            return _report(ip, config, steps, reading, cases)
        steps.append(Step("architecture-supported", True, detail=Architecture.AARCH64.value))

        identity = _run_step("read_identity", session.read_identity, serialize=_identity_dict)
        steps.append(identity)
        if not identity.ok:
            return _report(ip, config, steps, reading, cases)
        reading["identity"] = identity.detail

        with tempfile.NamedTemporaryFile(
            "wb",
            prefix="h25-scope-",
            suffix=".bin",
            delete=False,
        ) as handle:
            handle.write(b"h25 placeholder; never uploaded")
            package_path = Path(handle.name)

        cases = run_cases(
            session.read_identity(),
            timeout_s=config.common.command_timeout_s,
            package_path=package_path,
        )
        for case in cases:
            name = "reject-board-" + "-and-".join(str(value) for value in case["board_ids"])
            steps.append(
                Step(
                    name,
                    bool(case["rejected"]) and bool(case["no_remote_io"]),
                    detail=case,
                )
            )
    except Exception as exc:  # 诊断脚本：任何意外都要落成失败项，不吞掉状态
        steps.append(Step("probe", False, error=_error(exc)))
    finally:
        if package_path is not None:
            package_path.unlink(missing_ok=True)
        steps.append(_run_step("close", session.close))
    return _report(ip, config, steps, reading, cases)


def _run_step(
    name: str,
    action: Any,
    *,
    serialize: Any | None = None,
) -> Step:
    """执行一步；异常转成失败项。"""
    try:
        value = action()
    except Exception as exc:
        return Step(name, False, error=_error(exc))
    return Step(name, True, detail=serialize(value) if serialize else value)


def _identity_dict(identity: DeviceInfo) -> dict[str, Any]:
    """把 ``DeviceInfo`` 转成报告字段。"""
    return {
        "ip": identity.ip,
        "arm_sn": identity.arm_sn,
        "arm_model": _enum_value(identity.arm_model),
        "controller_sn": identity.controller_sn,
        "controller_model": _enum_value(identity.controller_model),
        "architecture": _enum_value(identity.architecture),
        "axis_count": identity.axis_count,
        "device_type": identity.device_type,
    }


def _enum_value(value: Any) -> Any:
    return getattr(value, "value", value)


def _error(exc: BaseException) -> dict[str, str]:
    code = getattr(exc, "code", None)
    value = getattr(code, "value", type(exc).__name__)
    return {"code": str(value), "message": str(exc)}


def _report(
    ip: str,
    config: AppConfig,
    steps: list[Step],
    reading: dict[str, Any],
    cases: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "writes_performed": False,
        "reading": reading,
        "cases": cases,
        "steps": [step.as_dict() for step in steps],
    }


def exit_code(report: dict[str, Any]) -> int:
    """全部步骤通过返回 0；依赖/导入错误返回 2；否则返回 1。"""
    for step in report["steps"]:
        error = step.get("error")
        if error is not None and error["code"] in {"ModuleNotFoundError", "ImportError"}:
            return int(ExitCode.CONFIGURATION_ERROR)
    return (
        int(ExitCode.SUCCESS)
        if all(step["ok"] for step in report["steps"])
        else int(ExitCode.FAILURE)
    )


def _print_human(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"H25 板号范围探针：{report['ip']}")
    print("=" * 72)
    for step in report["steps"]:
        marker = "OK  " if step["ok"] else "FAIL"
        print(f"[{marker}] {step['name']}")
        if step["error"]:
            print(f"        [{step['error']['code']}] {step['error']['message']}")
    for case in report["cases"]:
        print("-" * 72)
        print(f"板号 {case['board_ids']}：{'拒绝' if case['rejected'] else '未拒绝'}")
        print(f"  failure_step={case['failure_step']} error_code={case['error_code']}")
        print(f"  boards_executed={case['boards_executed']}")
        print(f"  remote_commands={case['remote_commands']}")
        print(f"  uploads={case['uploads']} motor_enable_reads={case['motor_enable_reads']}")
    print("-" * 72)
    print("本探针只读身份；拒绝发生在任何远端命令/上传之前，未写设备。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="H25 板号 8/12 拒绝探针；只读身份，不执行烧写命令。",
    )
    parser.add_argument("--ip", default=DEFAULT_IP, help=f"控制器 IP（默认 {DEFAULT_IP}）")
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help=f"配置文件（默认 {DEFAULT_CONFIG_PATH}）",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    parser.add_argument(
        "--allow-scope-probe",
        action="store_true",
        help="确认允许用真实身份调用 BoardRequest 拒绝路径；缺少时拒绝执行",
    )
    args = parser.parse_args(argv)

    if not args.allow_scope_probe:
        print(
            "error: refusing to run the board-scope probe without --allow-scope-probe",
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

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        _print_human(report)
    return exit_code(report)


if __name__ == "__main__":
    raise SystemExit(main())
