"""Studio 离线安装联调。

用途：在维护窗口内，用真实包完成一次**只安装 Studio**的完整写路径，并复用
生产编排（设备锁、上传、备份、安装、关键文件校验、配置写回、安装后立即重启
Studio 服务并校验目标版本、清理备份、最多一次整机重启、复检），避免测试脚本
与实际升级逻辑分叉。

两阶段执行：

1. **只读预览**：连接设备、识别身份、读取版本、构建计划。此阶段不获取
   设备锁、不上传、不安装、不重启。
2. **实际安装**：仅当预览确认 Studio 项为 ``READY`` 且操作员显式授权时，调用
   生产 ``XarmUpgrader.run()``；它会在新会话中重新读取设备，再按固定流程执行。

Studio 与固件的差异：

* Studio 安装完成后，安装器立即停止并重启 Studio 服务，通过 WebSocket
  ``get_studio_info`` 读取版本并与目标版本比较；目标一致则立即清理
  ``software-bak`` 再继续后续模块，版本不一致停止当前设备并保留备份，启动
  失败只记 warning 并继续后续流程；整机仍按现有规则最多重启一次，显式传入
  ``--skip-controller-reboot`` 时跳过整机重启，仍在当前会话执行最终复检与清理；
* 安装脚本失败后的回滚保持原有逻辑；回滚本身失败记为
  ``STUDIO_ROLLBACK_FAILED``。

安全边界：

* 实际安装必须同时提供 ``--allow-studio-write`` 与 ``--confirm-version``；
  缺少任一参数时直接返回 ``2``，不连接设备；
* 只在**内存中**把 ``enabled_items`` 收窄为 ``studio``，配置文件本身不修改；
  其它已配置模块本轮不会执行；
* 预览发现 Studio 已是目标版本（``SKIPPED``）时，不执行任何写操作；
* ``--preview-only`` 只做只读预览，不需要写授权参数；
* ``--skip-controller-reboot`` 只跳过控制器整机重启，不跳过 Studio 服务重启、
  版本校验与复检后清理；默认不跳过；
* 安装阶段失败即停，不自动重试、不恢复驱动、不额外重启；
* 最终复检前操作员必须完成急停释放与授权使能，否则复检会因读版本失败
  而 ``FAILED``；此时先确认 Studio 确实已安装，再人工使能后用只读 smoke
  重新复检。本脚本不会自动使能或触发运动。

用法::

    # 只读预览：默认 IP 192.168.1.76，配置写在脚本顶部
    python scripts/hardware_studio_upgrade.py --preview-only

    # 实际安装：目标版本必须与配置中的 studio 目标一致
    python scripts/hardware_studio_upgrade.py  --confirm-version 2.8.0 --allow-studio-write

    # 实际安装但不重启控制器（仍重启 Studio 服务并复检）
    python scripts/hardware_studio_upgrade.py --confirm-version 2.8.0 \\
        --allow-studio-write --skip-controller-reboot

    # 机器可读输出
    python scripts/hardware_studio_upgrade.py --confirm-version 2.8.0 --allow-studio-write --json

退出码：``0`` 预览成功、无需升级或安装成功；``1`` 设备/预检/安装/复检
失败；``2`` 参数、配置、依赖或计划契约错误（未执行 Studio 写操作）。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, Protocol

from xarm_upgrader import XarmUpgrader
from xarm_upgrader.application.cancellation_service import CancellationService
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.ports import DeviceFactory as SessionFactory
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.config.loader import load_config_text
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import UpgradeError, VersionParseError
from xarm_upgrader.domain.models.results import BatchResult
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.exit_codes import ExitCode, exit_code_for_batch, exit_code_for_error
from xarm_upgrader.probes.report import (
    batch_summary as _batch_summary,
)
from xarm_upgrader.probes.report import (
    plan_item_dict as _plan_item_summary,
)
from xarm_upgrader.probes.report import (
    plan_summary,
)
from xarm_upgrader.probes.runner import Step
from xarm_upgrader.probes.runner import close_session as _close_session
from xarm_upgrader.probes.runner import error_details as _error


def _plan_summary(plan: UpgradePlan) -> dict[str, Any]:
    return plan_summary(plan, include_axis_versions=True)


#: 本脚本唯一允许执行的模块。
_STUDIO = UpgradeItemType.STUDIO

#: H8 测试台的便利默认值；实际连接后仍会执行完整身份与升级门禁。
DEFAULT_H8_IP = "192.168.1.76"

#: 脚本内置配置；修改目标版本、路径或超时时直接改这里。
INLINE_CONFIG = """
[common]
ip_file = ips.txt
items = studio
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


class PlanBuilder(Protocol):
    """只读构建升级计划。"""

    def build_plan(self, session: DeviceSession, request: BatchRequest) -> UpgradePlan: ...


#: 生产 ``XarmUpgrader.run()`` 的可注入替身；关键字参数与生产签名保持一致。
Runner = Callable[..., BatchResult]


def studio_only_config(config: AppConfig) -> AppConfig:
    """返回一个只在内存中启用 studio 的配置副本。

    配置文件本身不修改。收窄启用范围只会减少写操作，不会扩大：即使原配置
    启用了全部六个模块，本脚本也只会规划并执行 Studio。
    """
    if config.common.enabled_items == (_STUDIO,):
        return config
    common = replace(config.common, enabled_items=(_STUDIO,))
    return replace(config, common=common)


def execute(
    ip: str,
    config: AppConfig,
    *,
    preview_only: bool = False,
    skip_controller_reboot: bool = False,
    factory: SessionFactory | None = None,
    preflight: PlanBuilder | None = None,
    upgrade_runner: Runner | None = None,
    cancellation: CancellationCheck | None = None,
) -> dict[str, Any]:
    """先只读预览，再按授权决定是否执行 Studio 安装。

    ``skip_controller_reboot=True`` 只跳过最后那次控制器整机重启；Studio
    服务重启、版本校验与最终复检仍照常执行。所有预期错误都落成 ``Step``，
    不向调用方抛出；``exit_code`` 取各阶段错误码的最大值（``2`` 优先于 ``1``）。
    """
    session_factory = factory or XArmControllerFactory()
    builder = preflight or PreflightService()
    runner = upgrade_runner or _default_runner

    started = time.monotonic()
    steps: list[Step] = []
    codes: list[int] = []
    plan: UpgradePlan | None = None
    item: UpgradeItem | None = None
    batch: BatchResult | None = None
    writes_performed = False

    session = _open_session(session_factory, ip, config, steps, codes)
    if session is not None:
        try:
            plan = builder.build_plan(session, BatchRequest(ips=(ip,), config=config))
        except (ModuleNotFoundError, ImportError) as exc:
            steps.append(_failed("preview", exc))
            codes.append(int(ExitCode.CONFIGURATION_ERROR))
        except UpgradeError as exc:
            steps.append(_failed("preview", exc))
            codes.append(int(exit_code_for_error(exc)))
        except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
            steps.append(_failed("preview", exc))
            codes.append(int(ExitCode.FAILURE))
        else:
            steps.append(Step("preview", True, detail=_plan_summary(plan)))
        finally:
            _close_session(session, steps)

    if plan is not None:
        validation, item, validation_code = _validate_studio_plan(plan, config)
        steps.append(validation)
        if item is None:
            codes.append(validation_code)
        elif item.state is ModuleState.SKIPPED:
            steps.append(
                Step(
                    "write-skipped",
                    True,
                    detail="studio is already at the target version; no write performed",
                )
            )
        elif preview_only:
            steps.append(
                Step(
                    "write-skipped",
                    True,
                    detail="--preview-only: no write performed",
                )
            )
        else:
            writes_performed = True
            batch = _install(
                ip,
                config,
                runner,
                cancellation,
                steps,
                codes,
                skip_controller_reboot=skip_controller_reboot,
            )

    return _report(
        ip,
        config,
        preview_only=preview_only,
        skip_controller_reboot=skip_controller_reboot,
        steps=steps,
        plan=plan,
        batch=batch,
        writes_performed=writes_performed,
        exit_code=max(codes, default=0),
        duration_s=time.monotonic() - started,
    )


def _open_session(
    factory: SessionFactory,
    ip: str,
    config: AppConfig,
    steps: list[Step],
    codes: list[int],
) -> DeviceSession | None:
    """打开会话；失败时记录并返回 ``None``。"""
    try:
        return factory.open(ip, config=config)
    except (ModuleNotFoundError, ImportError) as exc:
        steps.append(_failed("open", exc))
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
    except UpgradeError as exc:
        steps.append(_failed("open", exc))
        codes.append(int(exit_code_for_error(exc)))
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("open", exc))
        codes.append(int(ExitCode.FAILURE))
    return None


def _install(
    ip: str,
    config: AppConfig,
    runner: Runner,
    cancellation: CancellationCheck | None,
    steps: list[Step],
    codes: list[int],
    *,
    skip_controller_reboot: bool = False,
) -> BatchResult | None:
    """调用生产编排执行一次 Studio 安装；返回批次结果或 ``None``。"""
    try:
        batch = runner(
            ips=(ip,),
            config=config,
            cancellation=cancellation,
            skip_controller_reboot=skip_controller_reboot,
        )
    except (ModuleNotFoundError, ImportError) as exc:
        steps.append(_failed("install", exc))
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
    except UpgradeError as exc:
        steps.append(_failed("install", exc))
        codes.append(int(exit_code_for_error(exc)))
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("install", exc))
        codes.append(int(ExitCode.FAILURE))
    else:
        steps.append(
            Step(
                "install",
                batch.succeeded,
                detail={
                    "succeeded": batch.succeeded,
                    "cancelled": batch.cancelled,
                    "devices": [f"{device.ip}: {device.state.value}" for device in batch.devices],
                },
            )
        )
        codes.append(int(exit_code_for_batch(batch)))
        return batch
    return None


def _validate_studio_plan(
    plan: UpgradePlan,
    config: AppConfig,
) -> tuple[Step, UpgradeItem | None, int]:
    """确认计划确实只有 Studio 一项，且目标版本与配置一致。

    返回 ``(step, item, exit_code)``。``item`` 非空表示可以继续判断是否需要
    安装；``exit_code`` 只在 ``item`` 为空时使用。
    """
    item_names = [planned.item.value for planned in plan.items]
    if len(plan.items) != 1 or plan.items[0].item is not _STUDIO:
        return (
            Step(
                "studio-only-plan",
                False,
                detail=item_names,
                error={
                    "code": "PLAN_NOT_STUDIO_ONLY",
                    "message": "the in-memory plan must contain exactly one studio item",
                },
            ),
            None,
            int(ExitCode.CONFIGURATION_ERROR),
        )

    item = plan.items[0]
    configured = config.target_for(_STUDIO)
    if not configured.is_parseable or not item.target_version.same_as(configured):
        return (
            Step(
                "studio-only-plan",
                False,
                detail={
                    "plan_target": item.target_version.normalized,
                    "configured_target": configured.normalized,
                },
                error={
                    "code": "PLAN_TARGET_MISMATCH",
                    "message": "the plan target does not match the configured studio target",
                },
            ),
            None,
            int(ExitCode.CONFIGURATION_ERROR),
        )

    if item.state not in (ModuleState.READY, ModuleState.SKIPPED):
        return (
            Step(
                "studio-only-plan",
                False,
                detail=item.state.value,
                error={
                    "code": "PLAN_STATE_INVALID",
                    "message": "studio plan state must be READY or SKIPPED",
                },
            ),
            None,
            int(ExitCode.FAILURE),
        )

    return (
        Step(
            "studio-only-plan",
            True,
            detail=_plan_item_summary(item),
        ),
        item,
        0,
    )


def _default_runner(
    *,
    ips: tuple[str, ...],
    config: AppConfig,
    cancellation: CancellationCheck | None = None,
    skip_controller_reboot: bool = False,
) -> BatchResult:
    """生产入口：复用完整批次/编排逻辑。"""
    return XarmUpgrader(ips, config).run(
        cancellation=cancellation,
        skip_controller_reboot=skip_controller_reboot,
    )


def _report(
    ip: str,
    config: AppConfig,
    *,
    preview_only: bool,
    steps: list[Step],
    plan: UpgradePlan | None,
    batch: BatchResult | None,
    writes_performed: bool,
    exit_code: int,
    duration_s: float = 0.0,
    skip_controller_reboot: bool = False,
) -> dict[str, Any]:
    """汇总为可序列化报告。"""
    reboot_note = (
        "Controller reboot is skipped by --skip-controller-reboot; final verification "
        "runs on the existing session."
        if skip_controller_reboot
        else "The controller is still rebooted at most once."
    )
    verification_note = (
        "Before final verification the arm must be emergency-stop released "
        "and enabled; the tool never enables or moves it."
        if skip_controller_reboot
        else "Before post-reboot verification the arm must be emergency-stop released "
        "and enabled; the tool never enables or moves it."
    )
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "mode": "preview" if preview_only else "install",
        "enabled_items": [item.value for item in config.common.enabled_items],
        "target_versions": {
            item.value: config.target_for(item).normalized for item in config.common.enabled_items
        },
        "writes_performed": writes_performed,
        "skip_controller_reboot": skip_controller_reboot,
        "duration_s": round(duration_s, 3),
        "exit_code": exit_code,
        "steps": [step.as_dict() for step in steps],
        "plan": None if plan is None else _plan_summary(plan),
        "batch": None if batch is None else _batch_report(batch),
        "notes": [
            "Only the studio module is enabled in memory; other configured modules "
            "are not executed.",
            "After installation the studio service is restarted immediately and its "
            "version is compared with the target; software-bak is removed only after "
            f"that verification passes. {reboot_note}",
            verification_note,
        ],
    }


def _batch_report(batch: BatchResult) -> dict[str, Any]:
    """批次摘要并在脚本报告中补充批次总耗时。"""
    data = _batch_summary(batch)
    data["duration_s"] = batch.duration_s
    return data


def _failed(name: str, exc: BaseException) -> Step:
    return Step(name, False, error=_error(exc))


def _print_human(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"H8 Studio 安装联调：{report['ip']}")
    print(f"配置：{report['config_path']}")
    print(f"模式：{'只读预览' if report['mode'] == 'preview' else '实际安装'}")
    skip_reboot = bool(report.get("skip_controller_reboot"))
    reboot_label = "跳过（--skip-controller-reboot）" if skip_reboot else "允许（最多一次）"
    print(f"控制器整机重启：{reboot_label}")
    print(f"启用模块（内存收窄）：{', '.join(report['enabled_items'])}")
    print(f"目标版本：{report['target_versions']}")
    print("=" * 72)
    for step in report["steps"]:
        marker = "OK  " if step["ok"] else "FAIL"
        print(f"[{marker}] {step['name']}")
        if step["detail"] is not None:
            print(json.dumps(step["detail"], ensure_ascii=False, indent=2, default=str))
        if step["error"]:
            print(f"        [{step['error']['code']}] {step['error']['message']}")
    if report["batch"] is not None:
        batch = report["batch"]
        print("-" * 72)
        batch_duration = _format_duration(batch.get("duration_s"))
        print(
            f"批次成功：{batch['succeeded']}；取消：{batch['cancelled']}；"
            f"批次耗时：{batch_duration}"
        )
        for device in batch["devices"]:
            device_duration = _format_duration(device.get("duration_s"))
            print(f"{device['ip']}: {device['state']}（设备耗时：{device_duration}）")
            for module in device["modules"]:
                detail = (
                    f" ({module['verified_version']})"
                    if module["verified_version"] is not None
                    else ""
                )
                print(f"  {module['item']}: {module['state']}{detail}")
            if device["message"]:
                print(f"  message: {device['message']}")
    print("-" * 72)
    if report["writes_performed"]:
        reboot_step = "跳过控制器重启" if skip_reboot else "最多一次重启"
        print(
            "本脚本已调用生产编排执行 Studio 写操作（上传/备份/安装/立即重启服务校验/"
            f"按需清理/{reboot_step}/复检）。"
        )
    else:
        print("未执行任何 Studio 写操作（未加锁、未上传、未安装、未重启）。")
    print(f"脚本总耗时：{_format_duration(report.get('duration_s'))}")
    if report["exit_code"] != 0:
        print(
            "提示：若复检失败并提示 servo/末端版本读取失败，请先确认急停已释放、"
            "设备已授权使能，再用只读 smoke 复检；安装后版本校验失败或重启服务失败时"
            " software-bak 会保留，不要手工删除这一唯一回滚点。"
        )


def _format_duration(value: Any) -> str:
    """把秒数格式化为人类可读的耗时文本；缺失时显示 ``-``。"""
    if value is None:
        return "-"
    return f"{float(value):.1f}s"


def build_parser() -> argparse.ArgumentParser:
    """构造参数解析器；默认值指向 H8 测试台，便于直接复跑。"""
    parser = argparse.ArgumentParser(
        description=(
            "H8 Studio 离线安装真机联调；实际安装会写设备，默认最多重启控制器一次，"
            "可用 --skip-controller-reboot 跳过。"
        ),
    )
    parser.add_argument(
        "--ip",
        default=DEFAULT_H8_IP,
        help=f"控制器 IP（默认 {DEFAULT_H8_IP}，H8 测试台）",
    )
    parser.add_argument(
        "--confirm-version",
        help="实际安装时必填；必须等于配置中的 studio 目标版本",
    )
    parser.add_argument(
        "--allow-studio-write",
        action="store_true",
        help="确认已获维护窗口授权，允许上传并安装 Studio；缺少此参数时拒绝实际安装",
    )
    parser.add_argument(
        "--preview-only",
        action="store_true",
        help="只做只读预览，不获取锁、不上传、不安装、不重启",
    )
    parser.add_argument(
        "--skip-controller-reboot",
        action="store_true",
        help="跳过全部模块成功后的控制器整机重启；仍执行 Studio 服务重启、版本校验与最终复检",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.preview_only and not args.allow_studio_write:
        print(
            "error: refusing to write studio without --allow-studio-write; "
            "this script requires an approved maintenance window",
            file=sys.stderr,
        )
        return int(ExitCode.CONFIGURATION_ERROR)
    if not args.preview_only and args.confirm_version is None:
        print(
            "error: --confirm-version is required when installing studio",
            file=sys.stderr,
        )
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        config = _load_config()
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    config = studio_only_config(config)
    try:
        configured_target = config.target_for(_STUDIO)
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
        if not configured_target.is_parseable or not confirmed.same_as(configured_target):
            print(
                f"error: --confirm-version {confirmed.raw!r} does not match the "
                f"configured studio target {configured_target.raw!r}",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)

    try:
        if args.preview_only:
            report = execute(
                args.ip,
                config,
                preview_only=True,
                skip_controller_reboot=args.skip_controller_reboot,
            )
        else:
            cancellation = CancellationService()
            with cancellation.install_sigint_handler() as token:
                report = execute(
                    args.ip,
                    config,
                    cancellation=token,
                    skip_controller_reboot=args.skip_controller_reboot,
                )
    except KeyboardInterrupt:
        print(
            "cancelled by operator; no further write was started",
            file=sys.stderr,
        )
        return int(ExitCode.FAILURE)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        _print_human(report)
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
