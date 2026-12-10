"""H19 末端板（End IO，板号 9）烧写联调脚本。

复用生产 ``run_upgrade()``：只启用 end_io，预检构建计划后由生产
``EndIOUpgrader`` → ``ControllerFlashTool`` 烧写 9 号板，成功后最多重启一次
并复检末端版本。脚本不复制锁、上传、烧写、重启或复检逻辑。

Boot ID 规则（``domain/policies/boot.py``）：``flash.py`` 用**当前**末端
版本决定 9 号板进入哪个 Boot——1.x → ``AA 01``，2.x/3.x → ``AA 09``，其它
major 阻断。预览会显示本次将使用的 Boot ID；它不是配置项，也不允许猜测。

安全边界：

* 只读预览不获取锁、不上传、不烧写、不重启；
* 实际烧写必须同时提供 ``--confirm-version``、``--allow-end-io-write`` 与
  ``--ack-platform-recovery``，且目标版本必须等于配置中的 end_io 目标；
* 末端板烧写**不要求断使能**：断使能门禁只用于 Servo/关节（板号 1-7）。
  但预检需要读取版本，仍然不要按急停：急停 state 4 会让版本读取返回
  code 10；
* 失败即停，不重试、不继续其它板、不自动重启；操作员手动重启控制器恢复
  驱动/服务，仍不行再硬重启（H23）；
* 成功后重启一次并复检末端版本；重启窗口内操作员必须使能机械臂，否则
  自动复检会因版本不可读而 ``FAILED``。脚本不使能、不运动。

用法::

    # 只读预览：默认读取 configs/.h19_config.ini、默认 IP 192.168.1.76
    python scripts/hardware_end_io_upgrade.py --preview-only

    # 实际烧写：目标版本必须与配置中的 end_io 目标一致
    python scripts/hardware_end_io_upgrade.py \\
        --confirm-version 3.1.6 --allow-end-io-write --ack-platform-recovery

    # 机器可读输出
    python scripts/hardware_end_io_upgrade.py \\
        --confirm-version 3.1.6 --allow-end-io-write \\
        --ack-platform-recovery --json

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
from xarm_upgrader.domain.exceptions import (
    UpgradeError,
    VersionParseError,
    VersionPolicyError,
)
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.results import BatchResult
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.policies.boot import end_io_boot_id
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.exit_codes import ExitCode, exit_code_for_batch, exit_code_for_error

#: 本脚本唯一允许执行的模块。
_END_IO = UpgradeItemType.END_IO

#: H19 测试台的便利默认值；实际连接后仍会执行完整身份与升级门禁。
DEFAULT_H19_IP = "192.168.1.76"
DEFAULT_H19_CONFIG_PATH = "configs/.h19_config.ini"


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


def end_io_only_config(config: AppConfig) -> AppConfig:
    """返回一个只在内存中启用 end_io 的配置副本。"""
    if config.common.enabled_items == (_END_IO,):
        return config
    common = replace(config.common, enabled_items=(_END_IO,))
    return replace(config, common=common)


def execute(
    ip: str,
    config: AppConfig,
    *,
    preview_only: bool = False,
    allow_end_io_write: bool = False,
    ack_platform_recovery: bool = False,
    factory: SessionFactory | None = None,
    preflight: PlanBuilder | None = None,
    upgrade_runner: Runner | None = None,
    cancellation: CancellationCheck | None = None,
) -> dict[str, Any]:
    """预览或执行一次 End IO 烧写；所有预期错误都落成步骤。"""
    session_factory = factory or XArmControllerFactory()
    builder = preflight or PreflightService()
    runner = upgrade_runner or _default_runner
    token = cancellation or CancellationToken()

    steps: list[Step] = []
    codes: list[int] = []
    plan: UpgradePlan | None = None
    item: UpgradeItem | None = None
    batch: BatchResult | None = None
    writes_performed = False

    _check_local_resources(builder, config, steps, codes)

    session = _open_session(session_factory, ip, config, steps, codes)
    if session is not None:
        try:
            plan = _preview(session, ip, config, builder, steps, codes)
            if plan is not None:
                item = _validate_plan(plan, config, steps, codes)
        finally:
            _close_session(session, steps)

    if item is not None:
        if preview_only:
            steps.append(
                Step(
                    "write-skipped",
                    True,
                    detail="--preview-only: no lock, upload, flash, or reboot was started",
                )
            )
        elif item.state is ModuleState.SKIPPED:
            steps.append(
                Step(
                    "write-skipped",
                    True,
                    detail="the end io board is already at the target version; no write performed",
                )
            )
        elif not allow_end_io_write:
            steps.append(
                Step(
                    "write-authorized",
                    False,
                    error={
                        "code": "END_IO_WRITE_NOT_AUTHORIZED",
                        "message": "--allow-end-io-write is required to flash board 9",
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
    steps: list[Step],
    codes: list[int],
) -> UpgradeItem | None:
    """确认计划只有 end_io、目标一致，并算出 9 号板将使用的 Boot ID。"""
    names = [planned.item.value for planned in plan.items]
    if len(plan.items) != 1 or plan.items[0].item is not _END_IO:
        steps.append(
            Step(
                "end-io-only-plan",
                False,
                detail=names,
                error={
                    "code": "PLAN_NOT_END_IO_ONLY",
                    "message": "the in-memory plan must contain exactly one end_io item",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    item = plan.items[0]
    configured = config.target_for(_END_IO)
    if not configured.is_parseable or not item.target_version.same_as(configured):
        steps.append(
            Step(
                "end-io-only-plan",
                False,
                detail={
                    "plan_target": item.target_version.normalized,
                    "configured_target": configured.normalized,
                },
                error={
                    "code": "PLAN_TARGET_MISMATCH",
                    "message": "the plan target does not match the configured end_io target",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    if item.state not in (ModuleState.READY, ModuleState.SKIPPED):
        steps.append(
            Step(
                "end-io-only-plan",
                False,
                detail=item.state.value,
                error={
                    "code": "END_IO_PLAN_STATE_INVALID",
                    "message": "end_io plan state must be READY or SKIPPED",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    if item.state is ModuleState.READY and item.package is None:
        steps.append(
            Step(
                "end-io-only-plan",
                False,
                error={
                    "code": "PLAN_PACKAGE_MISSING",
                    "message": "a READY end_io plan must carry exactly one package",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    current = plan.versions.end_io or item.current_version
    boot_id: int | None = None
    if item.state is ModuleState.READY:
        try:
            if current is None:
                raise VersionPolicyError(
                    "the end io version was not read; refusing to guess a boot id",
                    stage="boot",
                )
            boot_id = end_io_boot_id(current)
        except VersionPolicyError as exc:
            steps.append(
                Step(
                    "end-io-only-plan",
                    False,
                    detail={"current_version": _version_text(current)},
                    error={
                        "code": getattr(exc.code, "value", type(exc).__name__),
                        "message": str(exc),
                    },
                )
            )
            codes.append(int(ExitCode.CONFIGURATION_ERROR))
            return None

    steps.append(
        Step(
            "end-io-only-plan",
            True,
            detail={
                **_plan_item_summary(item),
                "board_id": 9,
                "boot_id": boot_id,
                "boot_id_source": _version_text(current),
                "note": (
                    "board 9 uses boot id 1 for end io 1.x and boot id 9 for 2.x/3.x; "
                    "end io flashing does not require the arm to be disabled"
                ),
            },
        )
    )
    return item


def _run_batch(
    ip: str,
    config: AppConfig,
    runner: Runner,
    cancellation: CancellationCheck,
    steps: list[Step],
    codes: list[int],
) -> BatchResult | None:
    """调用生产 ``run_upgrade()`` 执行 End IO 模块。"""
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
    preview_only: bool,
    steps: list[Step],
    plan: UpgradePlan | None,
    batch: BatchResult | None,
    writes_performed: bool,
    exit_code: int,
) -> dict[str, Any]:
    """汇总为可序列化报告。"""
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "mode": "preview" if preview_only else "end-io-write",
        "enabled_items": [item.value for item in config.common.enabled_items],
        "target_versions": {
            item.value: config.target_for(item).normalized for item in config.common.enabled_items
        },
        "writes_performed": writes_performed,
        "exit_code": exit_code,
        "steps": [step.as_dict() for step in steps],
        "plan": None if plan is None else _plan_summary(plan),
        "batch": None if batch is None else _batch_summary(batch),
        "notes": [
            "End IO uses board id 9. The boot id is chosen from the end io version read "
            "during preflight: 1.x -> 1 (AA 01), 2.x/3.x -> 9 (AA 09); other majors are "
            "refused. No default is guessed.",
            "End IO flashing does not require the arm to be disabled; the disabled-arm "
            "gate applies only to servo boards 1-7. Versions must still be readable, so "
            "do not press the emergency stop (code 10).",
            "A failure stops the device, does not retry, does not continue with other boards, "
            "and does not reboot. The operator must reboot the controller manually; a "
            "controller reboot restores the services. If that fails, hard-reboot (H23).",
            "After a successful flash the controller reboots once and the end io version is "
            "verified. The arm must be enabled within the reboot window, otherwise automatic "
            "verification fails because versions are unreadable; the script never enables "
            "or moves the arm.",
            "Only the new-board path (2.x/3.x -> boot id 9) can be exercised on the current "
            "rig. Verifying 1.x -> boot id 1 requires a V1.x end io board (H40).",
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
    print(f"H19 End IO 烧写联调：{report['ip']}")
    print(f"配置：{report['config_path']}")
    print(f"模式：{'只读预览' if report['mode'] == 'preview' else '末端板实际烧写'}")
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
        print("本次已调用生产编排执行末端板烧写；成功后会重启一次并复检末端版本。")
    else:
        print("未执行任何烧写（未加锁、未上传、未烧写、未重启）。")
    if report["exit_code"] != 0:
        print(
            "提示：烧写失败时不要继续操作；先由操作员手动重启控制器恢复驱动/服务，"
            "仍不行再硬重启（H23）。"
        )


def build_parser() -> argparse.ArgumentParser:
    """构造参数解析器；默认值指向 H19 测试台。"""
    parser = argparse.ArgumentParser(
        description="H19 End IO（板号 9）烧写；生产路径成功后会重启一次。",
    )
    parser.add_argument(
        "--ip",
        default=DEFAULT_H19_IP,
        help=f"控制器 IP（默认 {DEFAULT_H19_IP}）",
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_H19_CONFIG_PATH,
        help=f"配置文件（默认 {DEFAULT_H19_CONFIG_PATH}，只启用 end_io）",
    )
    parser.add_argument(
        "--confirm-version",
        help="实际烧写时必填；必须等于配置中的 end_io 目标版本",
    )
    parser.add_argument(
        "--allow-end-io-write",
        action="store_true",
        help="确认已获维护窗口授权，允许烧写末端板；缺少此参数时拒绝执行",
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
    parser.add_argument(
        "--allow-preflight-co0",
        action="store_true",
        help=(
            "预检时临时置高 CO0 读取 servo/end_io 版本；只写可逆数字输出，"
            "不使能电机、不运动，结束后恢复 CO0"
        ),
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.preview_only:
        if not args.allow_end_io_write:
            print(
                "error: refusing to flash board 9 without --allow-end-io-write; "
                "this script requires an approved maintenance window",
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
                "error: --confirm-version is required when flashing board 9",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)

    try:
        config = load_config(args.config)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    if args.allow_preflight_co0:
        config = replace(
            config,
            common=replace(config.common, preflight_co0=True),
        )
    config = end_io_only_config(config)
    try:
        configured_target = config.target_for(_END_IO)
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
                f"configured end_io target {configured_target.raw!r}",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)

    try:
        if args.preview_only:
            report = execute(args.ip, config, preview_only=True)
        else:
            cancellation = CancellationService()
            with cancellation.install_sigint_handler() as token:
                report = execute(
                    args.ip,
                    config,
                    allow_end_io_write=True,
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
