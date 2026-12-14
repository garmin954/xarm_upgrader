"""H44 受控生产预检 CO0 真机探针。

用途：验证生产 ``PreflightService.build_plan()`` 在显式开启
``common.preflight_co0=true`` 时，能在控制器未使能、servo/end_io 版本
不可读的状态下完成预检：

1. 连接并读取架构；
2. 置高 CO0（可逆数字输出）；
3. 读取身份并完成 SN/机型/控制器/架构校验；
4. 把 CO0 拉低再拉高，重新打开版本窗口；
5. 轮询读取六类版本；
6. 恢复 CO0 原值；
7. 解析唯一包并生成计划。

本探针只调用生产预检，不获取设备锁、不上传、不安装、不烧写、不重启、
不使能、不运动。它不替代正常升级流程，也不是默认行为：必须显式配置
``preflight_co0 = true``。

用法::

    python scripts/hardware_preflight_co0.py --ip 192.168.1.76
    python scripts/hardware_preflight_co0.py --ip 192.168.1.76 --json

退出码：``0`` 预检成功；``1`` 设备/预检失败；``2`` 参数或配置错误。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Protocol

from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.config.loader import load_config_text
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.exceptions import ConfigurationError, UpgradeError
from xarm_upgrader.domain.models.upgrade import UpgradePlan
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.exit_codes import ExitCode, exit_code_for_error
from xarm_upgrader.infrastructure.logging import logging_run

DEFAULT_IP = "192.168.1.76"

#: 脚本内置配置；修改目标版本、路径或超时时直接改这里。
INLINE_CONFIG = """
[common]
ip_file = ips.txt
items = firmware,studio,servo,end_io,safe,pwr
allow_arm_models = XI1305
preflight_co0 = true
reboot_wait_s = 180
connect_timeout_s = 10
command_timeout_s = 180
retry = 1
flash_retry = 0
log_dir = log

[Paths]
package_root = packages
flash_tool_dir = tools

[Versions]
firmware_xarm = 2.8.2
studio_xarm = 2.8.0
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


class PlanBuilder(Protocol):
    """只读构建升级计划。"""

    def build_plan(self, session: DeviceSession, request: BatchRequest) -> UpgradePlan: ...


def execute(
    ip: str,
    config: AppConfig,
    *,
    factory: DeviceFactory | None = None,
    builder: PlanBuilder | None = None,
) -> dict[str, Any]:
    """执行一次生产预检；所有预期错误都抛 ``UpgradeError``。"""
    if not config.common.preflight_co0:
        raise ConfigurationError(
            "H44 requires common.preflight_co0 = true; refusing to run without "
            "the explicit CO0 preflight switch",
            stage="h44",
        )

    session_factory = factory or XArmControllerFactory()
    session = session_factory.open(ip, config=config)
    try:
        plan = (builder or PreflightService()).build_plan(
            session,
            BatchRequest(ips=(ip,), config=config),
        )
    finally:
        session.close()

    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "preflight_co0": True,
        "writes_performed": False,
        "device": {
            "arm_sn": plan.device.arm_sn,
            "arm_model": plan.device.arm_model.value,
            "controller_sn": plan.device.controller_sn,
            "controller_model": plan.device.controller_model.value,
            "architecture": plan.device.architecture.value,
            "axis_count": plan.device.axis_count,
        },
        "requires_reboot": plan.requires_reboot,
        "items": [
            {
                "item": planned.item.value,
                "state": planned.state.value,
                "current_version": (
                    None if planned.current_version is None else planned.current_version.normalized
                ),
                "target_version": planned.target_version.normalized,
                "package": None if planned.package is None else str(planned.package.path),
            }
            for planned in plan.items
        ],
        "warnings": list(plan.warnings),
        "notes": list(plan.notes),
    }


def _print_human(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"H44 受控生产预检 CO0：{report['ip']}")
    print("=" * 72)
    device = report["device"]
    print(
        "device: "
        f"{device['arm_sn']} / {device['arm_model']} / "
        f"{device['controller_sn']} / {device['controller_model']} / "
        f"{device['architecture']} / {device['axis_count']} axes"
    )
    for item in report["items"]:
        current = item["current_version"] or "-"
        print(f"{item['item']:<9} {item['state']:<7} {current} -> {item['target_version']}")
    print(f"requires_reboot={report['requires_reboot']}")
    for warning in report["warnings"]:
        print(f"warning: {warning}")
    print("-" * 72)
    print("未执行模块安装、上传、烧写、重启、使能或运动；CO0 已由预检恢复。")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="H44 受控生产预检 CO0 真机探针（只读预检，不安装、不重启）。",
    )
    parser.add_argument("--ip", default=DEFAULT_IP, help=f"控制器 IP（默认 {DEFAULT_IP}）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = _load_config()
        with logging_run(config.common.log_dir):
            report = execute(args.ip, config)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(exit_code_for_error(exc))
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(ExitCode.FAILURE)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        _print_human(report)
    return int(ExitCode.SUCCESS)


if __name__ == "__main__":
    raise SystemExit(main())
