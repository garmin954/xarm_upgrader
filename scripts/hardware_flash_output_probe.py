"""H21 真实 ``flash.py`` 输出解析探针（只读）。

用途：在目标控制器上运行真实 ``flash.py`` 的**空 servo 列表**路径，取得
真实的 ``ALL_SUCCEED_FLAG:F`` 输出并用 ``evaluate_flash_output()`` 判定：

* ``flash_joint_firmware(axis, [])`` 在 ``servo_ids`` 为空时于驱动切换前
  直接返回 ``False``；
* 不执行 kill、不 ``rmmod`` / ``insmod``、不 ``chmod``、不打开串口、
  不上传、不烧写、不重启；
* ``flash.py`` 的 ``finally`` 仍会输出 ``ALL_SUCCEED_FLAG:F``；
* 进程退出码为 0，因为 ``flash.py`` 的 ``__main__`` 不调用
  ``sys.exit(succeed)``。

这正好覆盖 H21 的核心：**退出码 0 但标记 F 仍判失败**。

安全边界：

* 只读连接，读取架构与身份后执行一次空列表探针；
* 不获取设备锁、不上传、不安装、不烧写、不使能、不重启；
* 远端脚本必须已存在，缺失时直接失败，不自动上传工具；
* 必须显式传 ``--allow-output-probe``，确认已知晓会执行真实 ``flash.py``
  代码（虽然空列表路径不触碰硬件）。

用法::

    # 配置写在脚本顶部；下面只列运行模式
    python scripts/hardware_flash_output_probe.py --ip 192.168.1.76 \
        --allow-output-probe
    python scripts/hardware_flash_output_probe.py --ip 192.168.1.76 \
        --allow-output-probe --json

退出码：``0`` 探针与判定全部符合预期；``1`` 连接、读取或判定失败；
``2`` 参数、配置、依赖或缺少授权参数。
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path
from typing import Any

from xarm_upgrader.config.loader import load_config_text
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.exceptions import UpgradeError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.exit_codes import ExitCode
from xarm_upgrader.infrastructure.logging.redaction import redact_text
from xarm_upgrader.probes.report import identity_dict as _identity_dict
from xarm_upgrader.probes.runner import Step
from xarm_upgrader.probes.runner import error_details as _error
from xarm_upgrader.upgrades.drivers.flash_tool import (
    REMOTE_FLASH_SCRIPT,
    REMOTE_TOOL_DIR,
    FlagState,
    evaluate_flash_output,
)

#: 缺省测试台；与其它 H 项脚本一致。
DEFAULT_IP = "192.168.1.76"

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


def build_probe_command(axis_count: int) -> str:
    """构造空 servo 列表探针命令。

    ``logging.basicConfig`` 让 ``flash.py`` 的 INFO 级 ``finally`` 日志
    真正写到 stderr；否则默认日志级别会丢掉 ``ALL_SUCCEED_FLAG``。
    """
    code = (
        "import logging; "
        "logging.basicConfig(level=logging.INFO); "
        "import flash; "
        f"print('PROBE_RET:', flash.flash_joint_firmware({axis_count}, []))"
    )
    return f"cd {shlex.quote(REMOTE_TOOL_DIR)} && python3 -c {shlex.quote(code)}"


def probe(
    ip: str,
    config: AppConfig,
    *,
    session_factory: Any | None = None,
) -> dict[str, Any]:
    """连接设备并执行 H21 探针；返回可序列化报告。"""
    factory = session_factory or XArmControllerFactory()
    session = factory.open(ip, config=config)
    steps: list[Step] = []
    reading: dict[str, Any] = {"architecture": None, "identity": None}
    output: dict[str, Any] | None = None

    try:
        steps.append(_run_step("connect", lambda: session.connect(config.common.connect_timeout_s)))
        if not steps[-1].ok:
            return _report(ip, config, steps, reading, output)

        architecture_step = _run_step("read_architecture", session.read_architecture)
        steps.append(architecture_step)
        if architecture_step.ok:
            reading["architecture"] = _enum_value(architecture_step.detail)
        if not architecture_step.ok or architecture_step.detail is not Architecture.AARCH64:
            steps.append(
                Step(
                    "architecture-supported",
                    False,
                    detail=_enum_value(architecture_step.detail),
                )
            )
            return _report(ip, config, steps, reading, output)
        steps.append(Step("architecture-supported", True, detail=Architecture.AARCH64.value))

        identity_step = _run_step(
            "read_identity",
            session.read_identity,
            serialize=_identity_dict,
        )
        steps.append(identity_step)
        if identity_step.ok:
            reading["identity"] = identity_step.detail
        else:
            return _report(ip, config, steps, reading, output)

        axis_count = int(identity_step.detail["axis_count"])
        tool_step = _run_step(
            "flash-tool-present",
            lambda: _require_tool_present(session, config),
        )
        steps.append(tool_step)
        if not tool_step.ok:
            return _report(ip, config, steps, reading, output)

        command = build_probe_command(axis_count)
        result_step = _run_step(
            "run-empty-servo-probe",
            lambda: session.execute_command(
                command,
                timeout_s=config.common.command_timeout_s,
            ),
        )
        steps.append(result_step)
        if not result_step.ok:
            return _report(ip, config, steps, reading, output)

        result: RemoteCommandResult = result_step.detail
        verdict = evaluate_flash_output(result)
        output = {
            "command": command,
            "exit_status": result.exit_status,
            "flag": verdict.flag.value,
            "single": [list(entry) for entry in verdict.single],
            "judged_succeeded": verdict.succeeded,
            "failures": list(verdict.failures),
            "stdout": redact_text(result.stdout),
            "stderr": redact_text(result.stderr),
        }
        steps.append(
            Step(
                "exit-status-zero",
                result.exit_status == 0,
                detail=result.exit_status,
            )
        )
        steps.append(
            Step(
                "flag-is-false",
                verdict.flag is FlagState.FALSE,
                detail=verdict.flag.value,
            )
        )
        steps.append(
            Step(
                "judged-as-failure",
                verdict.succeeded is False and verdict.error_code is not None,
                detail=verdict.reason,
            )
        )
    except Exception as exc:  # 诊断脚本：任何意外都要落成失败项，不吞掉状态
        steps.append(Step("probe", False, error=_error(exc)))
    finally:
        steps.append(_run_step("close", session.close))
    return _report(ip, config, steps, reading, output)


def _require_tool_present(session: Any, config: AppConfig) -> str:
    """确认远端 ``flash.py`` 已存在；缺失时报错，不上传工具。"""
    result = session.execute_command(
        f"test -f {REMOTE_FLASH_SCRIPT} && echo present || echo absent",
        timeout_s=config.common.command_timeout_s,
    )
    if not result.succeeded:
        raise RuntimeError(
            f"remote test failed with exit status {result.exit_status}: {result.stderr[:200]}"
        )
    if "present" not in result.stdout:
        raise RuntimeError(
            f"{REMOTE_FLASH_SCRIPT} does not exist; this probe never uploads "
            "the flash tool, run a normal flash preparation first"
        )
    return REMOTE_FLASH_SCRIPT


def _run_step(
    name: str,
    action: Any,
    *,
    serialize: Any | None = None,
) -> Step:
    """执行一步；异常转成失败项，保留原始 detail 供检查。"""
    try:
        value = action()
    except Exception as exc:
        return Step(name, False, error=_error(exc))
    detail = serialize(value) if serialize else value
    return Step(name, True, detail=detail)


def _enum_value(value: Any) -> Any:
    """枚举取 ``value``，其余原样返回。"""
    return getattr(value, "value", value)


def _report(
    ip: str,
    config: AppConfig,
    steps: list[Step],
    reading: dict[str, Any],
    output: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "writes_performed": False,
        "reading": reading,
        "probe_output": output,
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
    print(f"H21 真实 flash.py 输出解析探针：{report['ip']}")
    print("=" * 72)
    for step in report["steps"]:
        marker = "OK  " if step["ok"] else "FAIL"
        print(f"[{marker}] {step['name']}")
        if step["detail"] is not None:
            print(f"        {step['detail']}")
        if step["error"]:
            print(f"        [{step['error']['code']}] {step['error']['message']}")
    output = report["probe_output"]
    if output is not None:
        print("-" * 72)
        print(f"退出码：{output['exit_status']}")
        print(f"ALL_SUCCEED_FLAG：{output['flag']}")
        print(f"判定为成功：{output['judged_succeeded']}")
        if output["failures"]:
            print(f"失败原因：{'; '.join(output['failures'])}")
        print("stderr：")
        print(output["stderr"].rstrip())
    print("-" * 72)
    print("本探针走空 servo 列表路径：未 kill、未切换驱动、未打开串口、未烧写、未重启。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="H21 真实 flash.py 输出解析探针；只运行空 servo 列表路径。",
    )
    parser.add_argument("--ip", default=DEFAULT_IP, help=f"控制器 IP（默认 {DEFAULT_IP}）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    parser.add_argument(
        "--allow-output-probe",
        action="store_true",
        help="确认允许在设备上执行真实 flash.py 的空 servo 列表探针；缺少时拒绝执行",
    )
    args = parser.parse_args(argv)

    if not args.allow_output_probe:
        print(
            "error: refusing to run the flash.py probe without "
            "--allow-output-probe; the probe executes real flash.py code",
            file=sys.stderr,
        )
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        config = _load_config()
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
