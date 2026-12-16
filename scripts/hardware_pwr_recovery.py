"""PWR（电源板，板号 11）应急恢复烧写。

**用途**：控制器在 PWR 降级后停在 ``state 5``（not ready），整包版本读取
失败，正常 ``PreflightService`` 无法构建计划。此脚本走底层恢复路径：

1. 只读校验设备身份、架构（``uname -m``）、末端版本（``get_tgpio_version``，
   该值仍可读）；
2. 用 ``PackageValidator`` 校验本地 PWR 包（文件名、唯一匹配、SHA256）；
3. 直接用生产 ``ControllerFlashTool`` 烧写 11 号板；
4. 成功后按生产语义重启一次并等待重连。

**这不是正常升级路径**。它跳过了 ``PreflightService`` 的整包版本读取
（当前控制器读不到 servo/safe/pwr 版本），属于用户明确授权的应急恢复；
执行必须同时提供 ``--allow-pwr-recovery-write`` 与
``--ack-preflight-bypass``。恢复后仍应只读复检六类版本，再决定是否继续
其它测试。

安全边界：

* 预览只读，不获取锁、不上传、不烧写、不重启；
* 单板失败按 ``common.retry`` 重新执行 ``flash.py``；重试耗尽仍失败即停，
  不自动恢复；由操作员按 H23 处理；
* 不使能、不运动、不清理设备文件；
* ``--confirm-version`` 必须等于内联配置中的 pwr 目标。

用法::

    # 只读预览
    python scripts/hardware_pwr_recovery.py --preview-only

    # 应急恢复烧写
    python scripts/hardware_pwr_recovery.py --confirm-version 5.6.11 \
        --allow-pwr-recovery-write --ack-preflight-bypass

退出码：``0`` 预览通过、烧写成功并重启完成；``1`` 连接/烧写/重启失败；
``2`` 参数、配置、包校验或授权错误（未执行烧写）。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path
from typing import Any

from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.application.reboot_service import RebootService
from xarm_upgrader.config.constants import COMMAND_TIMEOUT_S
from xarm_upgrader.config.loader import load_config_text
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import UpgradeError, VersionParseError
from xarm_upgrader.domain.models.device import DeviceVersions
from xarm_upgrader.domain.models.upgrade import UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.exit_codes import ExitCode
from xarm_upgrader.probes.runner import error_details as _error
from xarm_upgrader.upgrades.drivers.board import PWR_BOARD_ID
from xarm_upgrader.upgrades.drivers.flash_tool import BoardRequest, ControllerFlashTool
from xarm_upgrader.upgrades.package_validation import PackageValidator

#: 应急恢复的默认目标与测试台。
_ITEM = UpgradeItemType.PWR
DEFAULT_IP = "192.168.1.86"

#: 脚本内置配置；修改目标版本或路径时直接改这里。
INLINE_CONFIG = """
[common]
ip_file = ips.txt
items = pwr
allow_arm_models = XI1305
reboot_wait_s = 180
connect_timeout_s = 10
retry = 1
log_dir = log

[Paths]
package_root = packages
flash_tool_dir = tools

[Versions]
firmware_xarm = 2.8.2
studio_xarm = 2.8.0
servo_1305 = 5.0.19
end_io_1305 = 3.1.6
safe_mini = 5.6.14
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


#: 本次故障前最后一次由生产批次确认的 PWR 版本；仅用于报告与 major 校验，
#: 不是实时读取值（控制器当前读不到 pwr 版本）。
LAST_KNOWN_PWR_VERSION = "5.5.4"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="PWR（板号 11）应急恢复烧写；跳过整包版本预检，需显式双重授权。",
    )
    parser.add_argument("--ip", default=DEFAULT_IP, help=f"控制器 IP（默认 {DEFAULT_IP}）")
    parser.add_argument("--confirm-version", help="实际烧写时必填；必须等于内联配置中的 pwr 目标")
    parser.add_argument(
        "--allow-pwr-recovery-write",
        action="store_true",
        help="确认已获授权执行 PWR 应急恢复烧写；缺少时拒绝执行",
    )
    parser.add_argument(
        "--ack-preflight-bypass",
        action="store_true",
        help="确认理解本次跳过整包版本预检（控制器当前读不到 servo/safe/pwr 版本）",
    )
    parser.add_argument("--preview-only", action="store_true", help="只读预览，不烧写、不重启")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    return parser


def _report(
    ip: str,
    config: AppConfig,
    *,
    preview_only: bool,
    steps: list[dict[str, Any]],
    flash: dict[str, Any] | None,
    reboot: dict[str, Any] | None,
    exit_code: int,
) -> dict[str, Any]:
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "mode": "preview" if preview_only else "pwr-recovery-write",
        "writes_performed": not preview_only,
        "exit_code": exit_code,
        "steps": steps,
        "flash": flash,
        "reboot": reboot,
        "notes": [
            "This is an emergency recovery path. It bypasses the full version "
            "preflight because the controller cannot read servo/safe/pwr versions "
            "in its current state. It was explicitly authorized by the project owner.",
            "Only board 11 (PWR) is flashed. Safe/End IO/Servo are not touched.",
            "The PWR current version used for the major check is the last version "
            f"confirmed by the production batch ({LAST_KNOWN_PWR_VERSION}), not a "
            "live read. The package itself is validated by exact version and SHA256.",
            "On failure, stop and follow H23: the operator reboots the controller; "
            "if that does not restore it, hard-reboot and escalate to the platform.",
            "After a successful flash and reboot, verify PWR 5.6.11 and the other "
            "five version classes with a read-only check before continuing.",
        ],
    }


def _step(
    name: str,
    ok: bool,
    *,
    required: bool = True,
    detail: Any = None,
    error: BaseException | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "ok": ok,
        "required": required,
        "detail": detail,
        "error": None if error is None else _error(error),
    }


def execute(
    ip: str,
    config: AppConfig,
    *,
    preview_only: bool = False,
    allow_write: bool = False,
    ack_preflight_bypass: bool = False,
    cancellation: CancellationToken | None = None,
) -> dict[str, Any]:
    """执行一次 PWR 应急恢复；所有预期错误都落成步骤。"""
    token = cancellation or CancellationToken()
    steps: list[dict[str, Any]] = []
    flash_report: dict[str, Any] | None = None
    reboot_report: dict[str, Any] | None = None

    try:
        target = config.target_for(_ITEM)
    except UpgradeError as exc:
        steps.append(_step("target", False, error=exc))
        return _report(
            ip,
            config,
            preview_only=preview_only,
            steps=steps,
            flash=None,
            reboot=None,
            exit_code=int(ExitCode.CONFIGURATION_ERROR),
        )

    factory = XArmControllerFactory()
    session = factory.open(ip, config=config)
    try:
        try:
            session.connect(config.common.connect_timeout_s)
        except (UpgradeError, OSError) as exc:
            steps.append(_step("connect", False, error=exc))
            return _report(
                ip,
                config,
                preview_only=preview_only,
                steps=steps,
                flash=None,
                reboot=None,
                exit_code=int(ExitCode.FAILURE),
            )
        steps.append(_step("connect", True, detail=ip))

        try:
            architecture = session.read_architecture()
            device = session.read_identity()
        except UpgradeError as exc:
            steps.append(_step("identity", False, error=exc))
            return _report(
                ip,
                config,
                preview_only=preview_only,
                steps=steps,
                flash=None,
                reboot=None,
                exit_code=int(ExitCode.FAILURE),
            )
        steps.append(
            _step(
                "identity",
                True,
                detail={
                    "ip": device.ip,
                    "arm_sn": device.arm_sn,
                    "arm_model": device.arm_model.value,
                    "controller_sn": device.controller_sn,
                    "controller_model": device.controller_model.value,
                    "architecture": architecture.value,
                    "axis_count": device.axis_count,
                },
            )
        )

        # 板号 11 不使用 ``io_version``；末端版本读不到时省略该参数，
        # 不编造默认值（flash.py 对 11 号板也不读取它）。
        end_io: Version | None = None
        try:
            end_io = session.read_end_io_version()  # type: ignore[attr-defined]
        except (UpgradeError, AttributeError) as exc:
            steps.append(_step("end-io-version", False, required=False, error=exc))
        else:
            steps.append(_step("end-io-version", True, detail=end_io.normalized))

        versions = DeviceVersions(
            pwr=Version.parse(LAST_KNOWN_PWR_VERSION),
            end_io=end_io,
        )
        try:
            resolved = PackageValidator().resolve(
                _ITEM,
                target,
                device=device,
                versions=versions,
                package_root=config.paths.package_root,
            )
        except UpgradeError as exc:
            steps.append(_step("package", False, error=exc))
            return _report(
                ip,
                config,
                preview_only=preview_only,
                steps=steps,
                flash=None,
                reboot=None,
                exit_code=int(ExitCode.CONFIGURATION_ERROR),
            )
        package = resolved.package
        steps.append(
            _step(
                "package",
                True,
                detail={
                    "board_id": PWR_BOARD_ID,
                    "target_version": target.normalized,
                    "last_known_current": LAST_KNOWN_PWR_VERSION,
                    "path": str(package.path),
                    "sha256": package.sha256,
                    "size_bytes": package.size_bytes,
                    "notes": list(resolved.notes),
                },
            )
        )

        if preview_only:
            steps.append(_step("write-skipped", True, detail="--preview-only"))
            return _report(
                ip,
                config,
                preview_only=preview_only,
                steps=steps,
                flash=None,
                reboot=None,
                exit_code=int(ExitCode.SUCCESS),
            )

        if not allow_write or not ack_preflight_bypass:
            steps.append(
                _step(
                    "write-authorized",
                    False,
                    error=ValueError(
                        "both --allow-pwr-recovery-write and --ack-preflight-bypass are required"
                    ),
                )
            )
            return _report(
                ip,
                config,
                preview_only=preview_only,
                steps=steps,
                flash=None,
                reboot=None,
                exit_code=int(ExitCode.CONFIGURATION_ERROR),
            )

        context = UpgradeContext(
            device=device,
            versions=versions,
            target_version=target,
            package_root=config.paths.package_root,
            flash_tool_dir=config.paths.flash_tool_dir,
            command_timeout_s=COMMAND_TIMEOUT_S,
            transfer_timeout_s=COMMAND_TIMEOUT_S,
            driver_retry=config.common.retry,
            cancellation=token,
        )
        try:
            flash_session = ControllerFlashTool().flash(
                session,
                context,
                [BoardRequest(board_id=PWR_BOARD_ID, package=package)],
                io_version=end_io,
            )
        except UpgradeError as exc:
            steps.append(_step("flash", False, error=exc))
            return _report(
                ip,
                config,
                preview_only=preview_only,
                steps=steps,
                flash=None,
                reboot=None,
                exit_code=int(ExitCode.FAILURE),
            )

        flash_report = {
            "succeeded": flash_session.succeeded,
            "failure_step": flash_session.failure_step,
            "error_code": (
                None if flash_session.error_code is None else flash_session.error_code.value
            ),
            "reason": flash_session.reason,
            "boards": [
                {
                    "board_id": board.board_id,
                    "succeeded": board.succeeded,
                    "exit_status": board.exit_status,
                    "flag": board.flag.value,
                    "failure_step": board.failure_step,
                    "error_code": (None if board.error_code is None else board.error_code.value),
                    "reason": board.reason,
                    "output_tail": list(board.output_tail),
                }
                for board in flash_session.boards
            ],
        }
        steps.append(
            _step(
                "flash",
                flash_session.succeeded,
                detail=flash_report,
            )
        )
        if not flash_session.succeeded:
            return _report(
                ip,
                config,
                preview_only=preview_only,
                steps=steps,
                flash=flash_report,
                reboot=None,
                exit_code=int(ExitCode.FAILURE),
            )

        outcome = RebootService().reboot_once_and_wait(
            session,
            timeout_s=config.common.reboot_wait_s,
            cancellation=token,
        )
        reboot_report = {
            "attempted": outcome.attempted,
            "ready": outcome.ready,
            "waited_s": outcome.waited_s,
            "connection_dropped": outcome.connection_dropped,
            "reason": outcome.reason,
        }
        steps.append(_step("reboot", outcome.succeeded, detail=reboot_report))
        return _report(
            ip,
            config,
            preview_only=preview_only,
            steps=steps,
            flash=flash_report,
            reboot=reboot_report,
            exit_code=int(ExitCode.SUCCESS if outcome.succeeded else ExitCode.FAILURE),
        )
    finally:
        with contextlib.suppress(Exception):
            session.close()


def _print_human(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"PWR 应急恢复烧写（板号 {PWR_BOARD_ID}）：{report['ip']}")
    print(f"配置：{report['config_path']}")
    print(f"模式：{'只读预览' if report['mode'] == 'preview' else '实际恢复烧写'}")
    print("=" * 72)
    for step in report["steps"]:
        marker = "OK  " if step["ok"] else "FAIL"
        print(f"[{marker}] {step['name']}")
        if step["detail"] is not None:
            print(json.dumps(step["detail"], ensure_ascii=False, indent=2, default=str))
        if step["error"]:
            print(f"        [{step['error']['code']}] {step['error']['message']}")
    print("-" * 72)
    if report["writes_performed"]:
        print("已走底层恢复路径；跳过整包版本预检，仅烧写 11 号板。")
    else:
        print("未执行任何烧写（未上传、未烧写、未重启）。")
    print("恢复后请只读复检 PWR 5.6.11 与其余五类版本，再决定后续测试。")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.preview_only:
        if not args.allow_pwr_recovery_write:
            print(
                "error: refusing PWR recovery without --allow-pwr-recovery-write",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)
        if not args.ack_preflight_bypass:
            print(
                "error: refusing PWR recovery without --ack-preflight-bypass; this "
                "path deliberately skips the full version preflight",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)
        if args.confirm_version is None:
            print("error: --confirm-version is required", file=sys.stderr)
            return int(ExitCode.CONFIGURATION_ERROR)

    try:
        config = _load_config()
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        target = config.target_for(_ITEM)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    if not args.preview_only:
        try:
            confirmed = Version.parse(args.confirm_version or "")
        except VersionParseError:
            print(
                f"error: --confirm-version {args.confirm_version!r} is not a valid version",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)
        if not target.is_parseable or not confirmed.same_as(target):
            print(
                f"error: --confirm-version {confirmed.raw!r} does not match the "
                f"configured pwr target {target.raw!r}",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)

    try:
        report = execute(
            args.ip,
            config,
            preview_only=args.preview_only,
            allow_write=args.allow_pwr_recovery_write,
            ack_preflight_bypass=args.ack_preflight_bypass,
        )
    except KeyboardInterrupt:
        print("cancelled by operator", file=sys.stderr)
        return int(ExitCode.FAILURE)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        _print_human(report)
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
