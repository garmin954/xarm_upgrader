"""Safe（安全板，板号 10）/ PWR（电源板，板号 11）烧写联调脚本。

复用生产 ``run_upgrade()``：一次只启用 safe 或 pwr 之一，由生产
``SafeUpgrader`` / ``PwrUpgrader`` → ``ControllerFlashTool`` 烧写对应板卡；
成功后最多重启一次并复检该模块版本。脚本不复制锁、上传、烧写、重启或
复检逻辑。

安全边界：

* 只读预览不获取锁、不上传、不烧写、不重启；
* 实际烧写必须同时提供 ``--confirm-version``、对应模块的写授权参数
  （``--allow-safe-write`` 或 ``--allow-pwr-write``）与
  ``--ack-platform-recovery``，且目标版本必须等于配置中的模块目标；
* 安全板/电源板烧写**不要求断使能**：断使能门禁只用于 Servo/关节
  （板号 1-7）。预检与复检只读取本模块（Safe 或 PWR）的版本；
  ``get_servo_version`` / ``get_tgpio_version`` 只在 Servo/End IO 升级时
  需要，不会成为本脚本的前置条件；
* 失败即停，不重试、不继续其它板、不自动重启；操作员手动重启控制器恢复
  驱动/服务，仍不行再硬重启（H23）；
* 成功后重启一次并复检本模块版本；复检不依赖 servo/end_io 版本读取，
  脚本不使能、不运动。

用法::

    # 只读预览：默认读取 configs/safe_config.ini、默认 IP 192.168.1.76
    python scripts/hardware_safe_pwr_upgrade.py --item safe --preview-only

    # 实际烧写 Safe 板：目标版本必须与配置中的 safe 目标一致
    python scripts/hardware_safe_pwr_upgrade.py --item safe \\
        --confirm-version 5.6.14 --allow-safe-write --ack-platform-recovery

    # PWR 同理（默认读取 configs/pwr_config.ini）
    python scripts/hardware_safe_pwr_upgrade.py --item pwr --preview-only
    python scripts/hardware_safe_pwr_upgrade.py --item pwr \\
        --confirm-version 5.5.4 --allow-pwr-write --ack-platform-recovery

退出码：``0`` 预览成功、无需升级或烧写并复检成功；``1`` 设备/预检/烧写/
重启/复检失败；``2`` 参数、配置、资源或计划契约错误（未执行烧写）。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from xarm_upgrader.api import run_upgrade
from xarm_upgrader.application.cancellation_service import (
    CancellationService,
    CancellationToken,
)
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.preflight_service import (
    LocalResourceReport,
    PreflightService,
)
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import UpgradeError, VersionParseError
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.results import BatchResult
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.exit_codes import ExitCode, exit_code_for_batch, exit_code_for_error
from xarm_upgrader.upgrades.drivers.pwr.upgrader import PWR_BOARD_ID
from xarm_upgrader.upgrades.drivers.safe.upgrader import SAFE_BOARD_ID

#: 本脚本允许的模块 -> 板号。
BOARD_IDS: dict[UpgradeItemType, int] = {
    UpgradeItemType.SAFE: SAFE_BOARD_ID,
    UpgradeItemType.PWR: PWR_BOARD_ID,
}

#: 模块 -> 默认测试配置；文件名按模块命名，不使用 H 编号。
DEFAULT_CONFIG_BY_ITEM: dict[UpgradeItemType, str] = {
    UpgradeItemType.SAFE: "configs/safe_config.ini",
    UpgradeItemType.PWR: "configs/pwr_config.ini",
}

#: H20 测试台的便利默认值；实际连接后仍会执行完整身份与升级门禁。
DEFAULT_IP = "192.168.1.76"


class SessionFactory(Protocol):
    """打开一个尚未连接的设备会话。"""

    def open(self, ip: str, *, config: AppConfig) -> DeviceSession: ...


class PlanBuilder(Protocol):
    """只读构建升级计划并检查本地资源。"""

    def validate_local_resources(self, config: AppConfig) -> LocalResourceReport: ...

    def build_plan(self, session: DeviceSession, request: BatchRequest) -> UpgradePlan: ...


#: 生产 ``run_upgrade()`` 的可注入替身；关键字参数与生产签名保持一致。
Runner = Callable[..., BatchResult]


@dataclass(frozen=True, slots=True)
class Step:
    """一个联调步骤的结果；``required=False`` 的失败不影响退出码。"""

    name: str
    ok: bool
    required: bool = True
    detail: Any = None
    error: dict[str, str] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "required": self.required,
            "detail": self.detail,
            "error": self.error,
        }


def item_only_config(config: AppConfig, item: UpgradeItemType) -> AppConfig:
    """返回一个只在内存中启用指定模块的配置副本。"""
    if config.common.enabled_items == (item,):
        return config
    common = replace(config.common, enabled_items=(item,))
    return replace(config, common=common)


def execute(
    ip: str,
    config: AppConfig,
    *,
    item: UpgradeItemType,
    preview_only: bool = False,
    allow_write: bool = False,
    ack_platform_recovery: bool = False,
    factory: SessionFactory | None = None,
    preflight: PlanBuilder | None = None,
    upgrade_runner: Runner | None = None,
    cancellation: CancellationCheck | None = None,
) -> dict[str, Any]:
    """预览或执行一次 Safe/PWR 烧写；所有预期错误都落成步骤。"""
    session_factory = factory or XArmControllerFactory()
    builder = preflight or PreflightService()
    runner = upgrade_runner or _default_runner
    token = cancellation or CancellationToken()

    steps: list[Step] = []
    codes: list[int] = []
    plan: UpgradePlan | None = None
    planned_item: UpgradeItem | None = None
    batch: BatchResult | None = None
    writes_performed = False

    if item not in BOARD_IDS:
        steps.append(
            Step(
                "item-supported",
                False,
                error={
                    "code": "ITEM_NOT_SUPPORTED",
                    "message": "this script only supports safe and pwr",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
    else:
        _check_local_resources(builder, config, steps, codes)

        session = _open_session(session_factory, ip, config, steps, codes)
        if session is not None:
            try:
                plan = _preview(session, ip, config, builder, steps, codes)
                if plan is not None:
                    planned_item = _validate_plan(plan, config, item, steps, codes)
            finally:
                _close_session(session, steps)

    if planned_item is not None:
        if preview_only:
            steps.append(
                Step(
                    "write-skipped",
                    True,
                    detail="--preview-only: no lock, upload, flash, or reboot was started",
                )
            )
        elif planned_item.state is ModuleState.SKIPPED:
            steps.append(
                Step(
                    "write-skipped",
                    True,
                    detail="the board is already at the target version; no write performed",
                )
            )
        elif not allow_write:
            steps.append(
                Step(
                    "write-authorized",
                    False,
                    error={
                        "code": "BOARD_WRITE_NOT_AUTHORIZED",
                        "message": (
                            f"--allow-{item.value}-write is required to flash "
                            f"board {BOARD_IDS[item]}"
                        ),
                    },
                )
            )
            codes.append(int(ExitCode.CONFIGURATION_ERROR))
        elif not ack_platform_recovery:
            steps.append(
                Step(
                    "write-authorized",
                    False,
                    error={
                        "code": "PLATFORM_RECOVERY_NOT_ACKNOWLEDGED",
                        "message": "--ack-platform-recovery is required; confirm that a "
                        "failed flash will be recovered by manually rebooting the controller, "
                        "and hard-rebooting if that does not restore the services (H23)",
                    },
                )
            )
            codes.append(int(ExitCode.CONFIGURATION_ERROR))
        else:
            writes_performed = True
            batch = _run_batch(ip, config, runner, token, steps, codes)

    return _report(
        ip,
        config,
        item=item,
        preview_only=preview_only,
        steps=steps,
        plan=plan,
        batch=batch,
        writes_performed=writes_performed,
        exit_code=max(codes, default=0),
    )


def _check_local_resources(
    builder: PlanBuilder,
    config: AppConfig,
    steps: list[Step],
    codes: list[int],
) -> None:
    """在连接设备前检查包与烧写工具；不读设备、不写设备。"""
    try:
        report = builder.validate_local_resources(config)
    except (ModuleNotFoundError, ImportError) as exc:
        steps.append(_failed("local-resources", exc))
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
    except UpgradeError as exc:
        steps.append(_failed("local-resources", exc))
        codes.append(int(exit_code_for_error(exc)))
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("local-resources", exc))
        codes.append(int(ExitCode.FAILURE))
    else:
        steps.append(
            Step(
                "local-resources",
                True,
                detail={
                    "checked": [str(path) for path in report.checked],
                    "warnings": list(report.warnings),
                },
            )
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


def _close_session(session: DeviceSession, steps: list[Step]) -> None:
    """关闭会话；关闭失败只记录，不影响已完成的结果。"""
    try:
        session.close()
    except Exception as exc:  # 诊断脚本：关闭异常不掩盖读取结果
        steps.append(Step("close", False, required=False, error=_error(exc)))
    else:
        steps.append(Step("close", True))


def _preview(
    session: DeviceSession,
    ip: str,
    config: AppConfig,
    builder: PlanBuilder,
    steps: list[Step],
    codes: list[int],
) -> UpgradePlan | None:
    """调用生产预检构建计划；失败时记录并返回 ``None``。"""
    try:
        plan = builder.build_plan(session, BatchRequest(ips=(ip,), config=config))
    except (ModuleNotFoundError, ImportError) as exc:
        steps.append(_failed("preview", exc))
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
    except UpgradeError as exc:
        steps.append(_failed("preview", exc))
        codes.append(int(exit_code_for_error(exc)))
    except Exception as exc:
        steps.append(_failed("preview", exc))
        codes.append(int(ExitCode.FAILURE))
    else:
        steps.append(Step("preview", True, detail=_plan_summary(plan)))
        return plan
    return None


def _validate_plan(
    plan: UpgradePlan,
    config: AppConfig,
    item: UpgradeItemType,
    steps: list[Step],
    codes: list[int],
) -> UpgradeItem | None:
    """确认计划只有指定模块、目标一致，并列出板号。"""
    step_name = f"{item.value}-only-plan"
    names = [planned.item.value for planned in plan.items]
    if len(plan.items) != 1 or plan.items[0].item is not item:
        steps.append(
            Step(
                step_name,
                False,
                detail=names,
                error={
                    "code": "PLAN_NOT_ITEM_ONLY",
                    "message": f"the in-memory plan must contain exactly one {item.value} item",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    planned = plan.items[0]
    configured = config.target_for(item)
    if not configured.is_parseable or not planned.target_version.same_as(configured):
        steps.append(
            Step(
                step_name,
                False,
                detail={
                    "plan_target": planned.target_version.normalized,
                    "configured_target": configured.normalized,
                },
                error={
                    "code": "PLAN_TARGET_MISMATCH",
                    "message": (
                        f"the plan target does not match the configured {item.value} target"
                    ),
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    if planned.state not in (ModuleState.READY, ModuleState.SKIPPED):
        steps.append(
            Step(
                step_name,
                False,
                detail=planned.state.value,
                error={
                    "code": "PLAN_STATE_INVALID",
                    "message": f"{item.value} plan state must be READY or SKIPPED",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    if planned.state is ModuleState.READY and planned.package is None:
        steps.append(
            Step(
                step_name,
                False,
                error={
                    "code": "PLAN_PACKAGE_MISSING",
                    "message": f"a READY {item.value} plan must carry exactly one package",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    steps.append(
        Step(
            step_name,
            True,
            detail={
                **_plan_item_summary(planned),
                "board_id": BOARD_IDS[item],
                "note": (
                    f"{item.value} flashing does not require the arm to be disabled; "
                    f"only the {item.value} version is read, so servo/end IO version "
                    "reads are not a gate for this module"
                ),
            },
        )
    )
    return planned


def _run_batch(
    ip: str,
    config: AppConfig,
    runner: Runner,
    cancellation: CancellationCheck,
    steps: list[Step],
    codes: list[int],
) -> BatchResult | None:
    """调用生产 ``run_upgrade()`` 执行指定模块。"""
    try:
        batch = runner(ips=(ip,), config=config, cancellation=cancellation)
    except (ModuleNotFoundError, ImportError) as exc:
        steps.append(_failed("batch", exc))
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
    except UpgradeError as exc:
        steps.append(_failed("batch", exc))
        codes.append(int(exit_code_for_error(exc)))
    except Exception as exc:
        steps.append(_failed("batch", exc))
        codes.append(int(ExitCode.FAILURE))
    else:
        steps.append(
            Step(
                "batch",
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


def _default_runner(
    *,
    ips: tuple[str, ...],
    config: AppConfig,
    cancellation: CancellationCheck | None = None,
) -> BatchResult:
    """生产入口：复用完整批次/编排逻辑。"""
    return run_upgrade(ips=ips, config=config, cancellation=cancellation)


def _report(
    ip: str,
    config: AppConfig,
    *,
    item: UpgradeItemType,
    preview_only: bool,
    steps: list[Step],
    plan: UpgradePlan | None,
    batch: BatchResult | None,
    writes_performed: bool,
    exit_code: int,
) -> dict[str, Any]:
    """汇总为可序列化报告。"""
    try:
        target_text = config.target_for(item).normalized
    except UpgradeError:
        target_text = None
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "item": item.value,
        "board_id": BOARD_IDS.get(item),
        "mode": "preview" if preview_only else f"{item.value}-write",
        "enabled_items": [enabled.value for enabled in config.common.enabled_items],
        "target_versions": {item.value: target_text},
        "writes_performed": writes_performed,
        "exit_code": exit_code,
        "steps": [step.as_dict() for step in steps],
        "plan": None if plan is None else _plan_summary(plan),
        "batch": None if batch is None else _batch_summary(batch),
        "notes": [
            f"This run only enables {item.value}; the production upgrader flashes "
            f"board {BOARD_IDS.get(item)}.",
            "Safe and PWR flashing do not require the arm to be disabled; the "
            "disabled-arm gate applies only to servo boards 1-7. This script reads "
            "only the safe/pwr version; servo/end IO version reads are required only "
            "for Servo/End IO upgrades and are not a gate here.",
            "A failure stops the device, does not retry, does not continue with other "
            "boards, and does not reboot. The operator must reboot the controller "
            "manually; a controller reboot restores the services. If that fails, "
            "hard-reboot (H23).",
            "After a successful flash the controller reboots once and the module "
            "version is verified. Verification reads only the safe/pwr version, so it "
            "does not depend on servo/end IO version reads; the script never enables "
            "or moves the arm.",
        ],
    }


def _plan_item_summary(item: UpgradeItem) -> dict[str, Any]:
    return {
        "item": item.item.value,
        "state": item.state.value,
        "current_version": _version_text(item.current_version),
        "target_version": _version_text(item.target_version),
        "package": (
            None
            if item.package is None
            else {
                "path": str(item.package.path),
                "sha256": item.package.sha256,
                "size_bytes": item.package.size_bytes,
            }
        ),
    }


def _plan_summary(plan: UpgradePlan) -> dict[str, Any]:
    return {
        "device": _device_dict(plan.device),
        "versions": _versions_dict(plan.versions),
        "requires_reboot": plan.requires_reboot,
        "items": [_plan_item_summary(item) for item in plan.items],
        "notes": list(plan.notes),
        "warnings": list(plan.warnings),
    }


def _device_dict(device: DeviceInfo) -> dict[str, Any]:
    return {
        "ip": device.ip,
        "arm_sn": device.arm_sn,
        "arm_model": device.arm_model.value,
        "controller_sn": device.controller_sn,
        "controller_model": device.controller_model.value,
        "architecture": device.architecture.value,
        "axis_count": device.axis_count,
        "device_type": device.device_type,
    }


def _versions_dict(versions: DeviceVersions) -> dict[str, Any]:
    return {
        "firmware": _version_text(versions.firmware),
        "studio": _version_text(versions.studio),
        "servo": [
            {"axis": entry.axis, "version": _version_text(entry.version)}
            for entry in versions.servo
        ],
        "end_io": _version_text(versions.end_io),
        "safe": _version_text(versions.safe),
        "pwr": _version_text(versions.pwr),
    }


def _batch_summary(batch: BatchResult) -> dict[str, Any]:
    return {
        "succeeded": batch.succeeded,
        "cancelled": batch.cancelled,
        "warnings": list(batch.warnings),
        "devices": [
            {
                "ip": device.ip,
                "state": device.state.value,
                "error_code": (None if device.error_code is None else device.error_code.value),
                "message": device.message,
                "duration_s": device.duration_s,
                "modules": [
                    {
                        "item": module.item.value,
                        "state": module.state.value,
                        "current_version": _version_text(module.current_version),
                        "target_version": _version_text(module.target_version),
                        "verified_version": _version_text(module.verified_version),
                        "error_code": (
                            None if module.error_code is None else module.error_code.value
                        ),
                        "message": module.message,
                    }
                    for module in device.modules
                ],
            }
            for device in batch.devices
        ],
    }


def _version_text(version: Version | None) -> str | None:
    return None if version is None else version.normalized


def _failed(name: str, exc: BaseException) -> Step:
    return Step(name, False, error=_error(exc))


def _error(exc: BaseException) -> dict[str, str]:
    """把异常转成稳定的机器可读错误。"""
    code = getattr(exc, "code", None)
    value = getattr(code, "value", type(exc).__name__)
    return {"code": str(value), "message": str(exc)}


def _print_human(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"H20 {report['item'].upper()} 板烧写联调：{report['ip']}（board {report['board_id']}）")
    print(f"配置：{report['config_path']}")
    print(f"模式：{'只读预览' if report['mode'] == 'preview' else '实际烧写'}")
    print(f"目标版本：{report['target_versions']}")
    print("=" * 72)
    for step in report["steps"]:
        marker = "OK  " if step["ok"] else "FAIL"
        print(f"[{marker}] {step['name']}")
        if step["detail"] is not None:
            print(json.dumps(step["detail"], ensure_ascii=False, indent=2, default=str))
        if step["error"]:
            print(f"        [{step['error']['code']}] {step['error']['message']}")
    batch = report["batch"]
    if batch is not None:
        print("-" * 72)
        print(f"批次成功：{batch['succeeded']}；取消：{batch['cancelled']}")
        for device in batch["devices"]:
            print(f"{device['ip']}: {device['state']}")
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
        print("本次已调用生产编排执行烧写；成功后会重启一次并复检模块版本。")
    else:
        print("未执行任何烧写（未加锁、未上传、未烧写、未重启）。")
    if report["exit_code"] != 0:
        print(
            "提示：烧写失败时不要继续操作；先由操作员手动重启控制器恢复驱动/服务，"
            "仍不行再硬重启（H23）。"
        )


def build_parser() -> argparse.ArgumentParser:
    """构造参数解析器；默认值指向 H20 测试台。"""
    parser = argparse.ArgumentParser(
        description="H20 Safe/PWR 板烧写；一次只烧一个模块，成功后会重启一次。",
    )
    parser.add_argument(
        "--item",
        required=True,
        choices=[UpgradeItemType.SAFE.value, UpgradeItemType.PWR.value],
        help="要烧写的模块：safe（板号 10）或 pwr（板号 11）",
    )
    parser.add_argument(
        "--ip",
        default=DEFAULT_IP,
        help=f"控制器 IP（默认 {DEFAULT_IP}）",
    )
    parser.add_argument(
        "--config",
        help="配置文件；省略时按模块使用 configs/safe_config.ini 或 configs/pwr_config.ini",
    )
    parser.add_argument(
        "--confirm-version",
        help="实际烧写时必填；必须等于配置中对应模块的目标版本",
    )
    parser.add_argument(
        "--allow-safe-write",
        action="store_true",
        help="确认已获维护窗口授权，允许烧写安全板（板号 10）",
    )
    parser.add_argument(
        "--allow-pwr-write",
        action="store_true",
        help="确认已获维护窗口授权，允许烧写电源板（板号 11）",
    )
    parser.add_argument(
        "--ack-platform-recovery",
        action="store_true",
        help="确认已具备 H23 恢复条件：失败后由操作员手动重启控制器，仍不行再硬重启",
    )
    parser.add_argument(
        "--preview-only",
        action="store_true",
        help="只做本地资源、身份、版本与计划校验，不烧写、不重启",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    return parser


def _authorized(args: argparse.Namespace, item: UpgradeItemType) -> bool:
    """返回对应模块的写授权是否齐备。"""
    if item is UpgradeItemType.SAFE:
        return bool(args.allow_safe_write)
    return bool(args.allow_pwr_write)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    item = UpgradeItemType(args.item)

    if not args.preview_only:
        if not _authorized(args, item):
            print(
                f"error: refusing to flash board {BOARD_IDS[item]} without "
                f"--allow-{item.value}-write; this script requires an approved "
                "maintenance window",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)
        if not args.ack_platform_recovery:
            print(
                "error: refusing to flash without --ack-platform-recovery; confirm that a "
                "failed flash will be recovered by manually rebooting the controller, and "
                "hard-rebooting if that does not restore the services (H23)",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)
        if args.confirm_version is None:
            print(
                f"error: --confirm-version is required when flashing {item.value}",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)

    config_path = args.config or DEFAULT_CONFIG_BY_ITEM[item]
    try:
        config = load_config(config_path)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    config = item_only_config(config, item)
    try:
        configured_target = config.target_for(item)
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
                f"configured {item.value} target {configured_target.raw!r}",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)

    try:
        if args.preview_only:
            report = execute(args.ip, config, item=item, preview_only=True)
        else:
            cancellation = CancellationService()
            with cancellation.install_sigint_handler() as token:
                report = execute(
                    args.ip,
                    config,
                    item=item,
                    allow_write=True,
                    ack_platform_recovery=True,
                    cancellation=token,
                )
    except KeyboardInterrupt:
        print(
            "cancelled by operator; a flash already in progress is not interrupted",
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
