"""H18 Servo 单轴烧写真机联调（``docs/HARDWARE_TESTS.md``）。

用途：在生产 7 轴全量烧写之前，先用**生产烧写引擎**只烧 1 个关节，验证
Boot 进入、Ymodem 传输、驱动切换与成功标记解析。生产 ``ServoUpgrader``
不变，仍按 1..axis_count 逐轴烧写；本脚本是测试专用入口，只把单个
``BoardRequest`` 交给 ``ControllerFlashTool.flash()``。

为什么需要单独的入口：``run_upgrade()`` 会执行整个 Servo 模块，当前设备
7 轴都是 ``5.0.19``，目标 ``5.0.18``，因此生产路径会连续烧写 7 轴。单轴
验证把爆炸半径缩小到 1 块驱动板；通过后再评估是否执行完整 7 轴路径。

安全边界（``docs/HARDWARE_TESTS.md`` L2 前置）：

* 实际烧写必须同时提供 ``--axis``、``--confirm-version``、
  ``--allow-servo-write`` 与 ``--ack-platform-recovery``；缺少任一参数返回
  ``2``，不连接设备；
* ``--ack-platform-recovery`` 要求操作员确认已具备 H23 恢复条件：失败后由
  操作员**手动重启控制器**，控制器启动会自动恢复关节驱动与服务；仍不行
  再**硬重启**；
* 烧写前必须断使能：``ControllerFlashTool`` 会读取每个关节的使能状态，任一
  轴仍使能即拒绝烧写，且不上传任何文件、不切换驱动；请在控制器/Studio 中
  断使能并保持控制器正常可读状态，**不要按急停**——急停状态下
  ``get_servo_version`` 返回 code 10，预检无法读取版本；
* ``--preview-only`` 只做本地资源检查、身份/版本读取与计划校验，不加锁、
  不上传、不烧写、不重启；
* 计划必须只有 servo 一项、目标与配置一致、所选轴当前版本与目标不同；
* 成功烧写后按生产语义**整机重启一次**并复检所选轴版本；其它轴必须保持
  原版本（证明没有误烧其它轴）；
* 烧写失败后**停止当前设备，不继续烧任何剩余关节**，不自动重试、不自动
  重启；由操作员先手动重启控制器，仍不行再硬重启（AGENTS.md 规则 7、9）；
* 本脚本不使能、不运动。重启后若机械臂未使能，版本复检会失败；此时先用
  只读 smoke 确认状态，再人工使能后复检。

单轴测试的最终状态：所选轴变成目标版本，其它轴保持原版本，形成**混合
版本**。验证通过后应尽快执行完整 7 轴升级或把该轴烧回原版本，不要在
混合状态下长期运行。

用法::

    # 只读预览：默认读取 configs/.h18_config.ini、默认 IP 192.168.1.76、检查第 1 轴
    python scripts/hardware_servo_single_axis.py --preview-only --axis 1

    # 实际单轴烧写（H23 恢复步骤到位后）
    python scripts/hardware_servo_single_axis.py --axis 1 \\
        --confirm-version 5.0.18 --allow-servo-write --ack-platform-recovery

退出码：``0`` 预览通过、无需烧写或单轴烧写并复检通过；``1`` 设备/预检/
烧写/重启/复检失败；``2`` 参数、配置、资源或计划契约错误（未执行烧写）。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, replace
from typing import Any, Protocol

from xarm_upgrader.application.cancellation_service import (
    CancellationService,
    CancellationToken,
)
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.preflight_service import (
    LocalResourceReport,
    PreflightService,
)
from xarm_upgrader.application.reboot_service import RebootOutcome, RebootService
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import UpgradeError, VersionParseError
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.upgrade import UpgradeContext, UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.exit_codes import ExitCode, exit_code_for_error
from xarm_upgrader.upgrades.drivers.flash_tool import (
    BoardRequest,
    ControllerFlashTool,
    FlashSession,
)

#: 本脚本唯一允许执行的模块。
_SERVO = UpgradeItemType.SERVO

#: H18 测试台的便利默认值；实际连接后仍会执行完整身份与升级门禁。
DEFAULT_H18_IP = "192.168.1.76"
DEFAULT_H18_CONFIG_PATH = "configs/.h18_config.ini"
DEFAULT_AXIS = 1


class SessionFactory(Protocol):
    """打开一个尚未连接的设备会话。"""

    def open(self, ip: str, *, config: AppConfig) -> DeviceSession: ...


class PlanBuilder(Protocol):
    """只读构建升级计划并检查本地资源。"""

    def validate_local_resources(self, config: AppConfig) -> LocalResourceReport: ...

    def build_plan(self, session: DeviceSession, request: BatchRequest) -> UpgradePlan: ...


class FlashTool(Protocol):
    """生产烧写引擎；单轴测试只传一个 ``BoardRequest``。"""

    def flash(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        boards: list[BoardRequest],
    ) -> FlashSession: ...


class Reboot(Protocol):
    """生产重启服务。"""

    def reboot_once_and_wait(
        self,
        session: DeviceSession,
        *,
        timeout_s: float,
        cancellation: CancellationCheck | None = None,
    ) -> RebootOutcome: ...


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


@dataclass(frozen=True, slots=True)
class PlanDecision:
    """计划校验结果：``should_write`` 为 ``False`` 时不得烧写。"""

    item: UpgradeItem
    should_write: bool


def servo_only_config(config: AppConfig) -> AppConfig:
    """返回一个只在内存中启用 servo 的配置副本。"""
    if config.common.enabled_items == (_SERVO,):
        return config
    common = replace(config.common, enabled_items=(_SERVO,))
    return replace(config, common=common)


def execute(
    ip: str,
    config: AppConfig,
    *,
    axis: int = DEFAULT_AXIS,
    preview_only: bool = False,
    allow_servo_write: bool = False,
    ack_platform_recovery: bool = False,
    factory: SessionFactory | None = None,
    preflight: PlanBuilder | None = None,
    flash_tool: FlashTool | None = None,
    reboot: Reboot | None = None,
    cancellation: CancellationCheck | None = None,
) -> dict[str, Any]:
    """预览或执行一次单轴 Servo 烧写；所有预期错误都落成步骤。"""
    session_factory = factory or XArmControllerFactory()
    builder = preflight or PreflightService()
    tool = flash_tool or ControllerFlashTool()
    reboot_service = reboot or RebootService()
    token = cancellation or CancellationToken()

    steps: list[Step] = []
    codes: list[int] = []
    plan: UpgradePlan | None = None
    flash: FlashSession | None = None
    reboot_outcome: RebootOutcome | None = None
    verification: dict[str, Any] | None = None
    writes_performed = False

    _check_local_resources(builder, config, steps, codes)

    session = _open_session(session_factory, ip, config, steps, codes)
    if session is not None:
        try:
            plan = _preview(session, ip, config, builder, steps, codes)
            if plan is not None:
                decision = _validate_plan(plan, config, axis, steps, codes)
                _motor_enable_probe(session, steps)
                if decision is not None:
                    if preview_only:
                        steps.append(
                            Step(
                                "write-skipped",
                                True,
                                detail=(
                                    "--preview-only: no lock, upload, flash, or reboot was started"
                                ),
                            )
                        )
                    elif not decision.should_write:
                        steps.append(
                            Step(
                                "write-skipped",
                                True,
                                detail="axis is already at the target version; no write performed",
                            )
                        )
                    elif not allow_servo_write:
                        steps.append(
                            Step(
                                "write-authorized",
                                False,
                                error={
                                    "code": "SERVO_WRITE_NOT_AUTHORIZED",
                                    "message": "--allow-servo-write is required to flash "
                                    "a servo board",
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
                                    "message": "--ack-platform-recovery is required; confirm the "
                                    "platform recovery steps for a switched driver and stopped "
                                    "controller services are available",
                                },
                            )
                        )
                        codes.append(int(ExitCode.CONFIGURATION_ERROR))
                    else:
                        writes_performed = True
                        flash, reboot_outcome, verification = _flash_one_axis(
                            session,
                            plan,
                            decision.item,
                            axis,
                            config,
                            tool,
                            reboot_service,
                            token,
                            steps,
                            codes,
                        )
        finally:
            _close_session(session, steps)

    return _report(
        ip,
        config,
        axis=axis,
        preview_only=preview_only,
        steps=steps,
        plan=plan,
        flash=flash,
        reboot=reboot_outcome,
        verification=verification,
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
    """关闭会话；生产会话在关闭时尽力释放设备锁。"""
    try:
        session.close()
    except Exception as exc:  # 诊断脚本：关闭异常不掩盖烧写/复检结果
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
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("preview", exc))
        codes.append(int(ExitCode.FAILURE))
    else:
        steps.append(Step("preview", True, detail=_plan_summary(plan)))
        return plan
    return None


def _validate_plan(
    plan: UpgradePlan,
    config: AppConfig,
    axis: int,
    steps: list[Step],
    codes: list[int],
) -> PlanDecision | None:
    """确认计划只有 servo、目标一致、所选轴需要烧写。"""
    names = [planned.item.value for planned in plan.items]
    if len(plan.items) != 1 or plan.items[0].item is not _SERVO:
        steps.append(
            Step(
                "servo-only-plan",
                False,
                detail=names,
                error={
                    "code": "PLAN_NOT_SERVO_ONLY",
                    "message": "the in-memory plan must contain exactly one servo item",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    item = plan.items[0]
    configured = config.target_for(_SERVO)
    if not configured.is_parseable or not item.target_version.same_as(configured):
        steps.append(
            Step(
                "servo-only-plan",
                False,
                detail={
                    "plan_target": item.target_version.normalized,
                    "configured_target": configured.normalized,
                },
                error={
                    "code": "PLAN_TARGET_MISMATCH",
                    "message": "the plan target does not match the configured servo target",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    if axis < 1 or axis > plan.device.axis_count:
        steps.append(
            Step(
                "servo-only-plan",
                False,
                detail={"axis": axis, "axis_count": plan.device.axis_count},
                error={
                    "code": "AXIS_OUT_OF_RANGE",
                    "message": f"axis must be 1..{plan.device.axis_count}",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    axis_version = next(
        (entry.version for entry in item.axis_versions if entry.axis == axis),
        None,
    )
    if axis_version is None:
        steps.append(
            Step(
                "servo-only-plan",
                False,
                detail={"axis": axis},
                error={
                    "code": "AXIS_VERSION_UNAVAILABLE",
                    "message": "the plan has no version for the selected axis",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    if item.state is ModuleState.READY and item.package is None:
        steps.append(
            Step(
                "servo-only-plan",
                False,
                error={
                    "code": "PLAN_PACKAGE_MISSING",
                    "message": "a READY servo plan must carry exactly one package",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    should_write = item.state is ModuleState.READY and not axis_version.same_as(item.target_version)
    if item.state not in (ModuleState.READY, ModuleState.SKIPPED):
        steps.append(
            Step(
                "servo-only-plan",
                False,
                detail=item.state.value,
                error={
                    "code": "SERVO_PLAN_STATE_INVALID",
                    "message": "servo plan state must be READY or SKIPPED",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    steps.append(
        Step(
            "servo-only-plan",
            True,
            detail={
                **_plan_item_summary(item),
                "axis": axis,
                "axis_current_version": axis_version.normalized,
                "should_write": should_write,
            },
        )
    )
    return PlanDecision(item=item, should_write=should_write)


def _motor_enable_probe(session: DeviceSession, steps: list[Step]) -> None:
    """只读显示各轴使能状态；烧写器会再次校验并在使能时拒绝。"""
    try:
        states = session.read_motor_enable_states()
    except Exception as exc:  # 诊断脚本：只读探测失败不掩盖计划结果
        steps.append(Step("motor-enable-states", False, required=False, error=_error(exc)))
        return
    enabled = [axis for axis, state in enumerate(states, start=1) if state]
    steps.append(
        Step(
            "motor-enable-states",
            True,
            required=False,
            detail={
                "enabled_axes": enabled,
                "all_disabled": not enabled,
                "note": "the flash is refused unless every joint is disabled",
            },
        )
    )


def _flash_one_axis(
    session: DeviceSession,
    plan: UpgradePlan,
    item: UpgradeItem,
    axis: int,
    config: AppConfig,
    tool: FlashTool,
    reboot_service: Reboot,
    cancellation: CancellationCheck,
    steps: list[Step],
    codes: list[int],
) -> tuple[FlashSession | None, RebootOutcome | None, dict[str, Any] | None]:
    """加锁 → 单轴烧写 → 成功后重启一次 → 复检。失败即停。"""
    if item.package is None:  # 已在计划校验中拒绝，这里只做类型收窄
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None, None, None

    try:
        session.acquire_upgrade_lock()
    except UpgradeError as exc:
        steps.append(_failed("acquire-lock", exc))
        codes.append(int(ExitCode.FAILURE))
        return None, None, None
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("acquire-lock", exc))
        codes.append(int(ExitCode.FAILURE))
        return None, None, None
    steps.append(Step("acquire-lock", True))

    context = _context(plan, item, config, cancellation)
    try:
        flash = tool.flash(session, context, [BoardRequest(board_id=axis, package=item.package)])
    except (ModuleNotFoundError, ImportError) as exc:
        steps.append(_failed("flash", exc))
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None, None, None
    except UpgradeError as exc:
        steps.append(_failed("flash", exc))
        codes.append(int(ExitCode.FAILURE))
        return None, None, None
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("flash", exc))
        codes.append(int(ExitCode.FAILURE))
        return None, None, None

    steps.append(Step("flash", flash.succeeded, detail=_flash_summary(flash)))
    if not flash.succeeded:
        codes.append(int(ExitCode.FAILURE))
        steps.append(
            Step(
                "failure-stop",
                True,
                detail="flashing failed: no retry, no further axes, no automatic reboot; "
                "the operator must reboot the controller manually and hard-reboot if that "
                "does not restore the joint driver and services",
            )
        )
        return flash, None, None

    try:
        outcome = reboot_service.reboot_once_and_wait(
            session,
            timeout_s=config.common.reboot_wait_s,
            cancellation=cancellation,
        )
    except UpgradeError as exc:
        steps.append(_failed("reboot", exc))
        codes.append(int(ExitCode.FAILURE))
        return flash, None, None
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("reboot", exc))
        codes.append(int(ExitCode.FAILURE))
        return flash, None, None

    steps.append(
        Step(
            "reboot",
            outcome.succeeded,
            detail={
                "attempted": outcome.attempted,
                "ready": outcome.ready,
                "waited_s": round(outcome.waited_s, 3),
                "connection_dropped": outcome.connection_dropped,
                "reason": outcome.reason,
            },
        )
    )
    if not outcome.succeeded:
        codes.append(int(ExitCode.FAILURE))
        steps.append(
            Step(
                "failure-stop",
                True,
                detail="reboot/reconnect failed: no retry and no second reboot",
            )
        )
        return flash, outcome, None

    verification = _verify_axis(session, plan, axis, item.target_version, steps, codes)
    return flash, outcome, verification


def _context(
    plan: UpgradePlan,
    item: UpgradeItem,
    config: AppConfig,
    cancellation: CancellationCheck,
) -> UpgradeContext:
    """从计划快照构造生产 ``UpgradeContext``，不重新读设备。"""
    return UpgradeContext(
        device=plan.device,
        versions=plan.versions,
        target_version=item.target_version,
        package_root=config.paths.package_root,
        flash_tool_dir=config.paths.flash_tool_dir,
        command_timeout_s=config.common.command_timeout_s,
        transfer_timeout_s=config.common.command_timeout_s,
        flash_retry=config.common.flash_retry,
        cancellation=cancellation,
    )


def _verify_axis(
    session: DeviceSession,
    plan: UpgradePlan,
    axis: int,
    target: Version,
    steps: list[Step],
    codes: list[int],
) -> dict[str, Any] | None:
    """重启后复检所选轴；其它轴必须保持原版本。"""
    try:
        versions = session.read_versions()
    except UpgradeError as exc:
        steps.append(_failed("verify-axis", exc))
        codes.append(int(ExitCode.FAILURE))
        return None
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("verify-axis", exc))
        codes.append(int(ExitCode.FAILURE))
        return None

    before = {entry.axis: entry.version.normalized for entry in plan.versions.servo}
    after = {entry.axis: entry.version.normalized for entry in versions.servo}
    selected = next(
        (entry.version for entry in versions.servo if entry.axis == axis),
        None,
    )
    others_before = {index: value for index, value in before.items() if index != axis}
    others_after = {index: value for index, value in after.items() if index != axis}
    verification = {
        "axis": axis,
        "axis_before": before.get(axis),
        "axis_after": None if selected is None else selected.normalized,
        "target": target.normalized,
        "axis_matches_target": selected is not None and selected.same_as(target),
        "other_axes_before": others_before,
        "other_axes_after": others_after,
        "other_axes_unchanged": others_after == others_before,
    }
    ok = verification["axis_matches_target"] and verification["other_axes_unchanged"]
    steps.append(Step("verify-axis", ok, detail=verification))
    if not ok:
        codes.append(int(ExitCode.FAILURE))
    return verification


def _flash_summary(flash: FlashSession) -> dict[str, Any]:
    return {
        "succeeded": flash.succeeded,
        "failure_step": flash.failure_step,
        "error_code": None if flash.error_code is None else flash.error_code.value,
        "reason": flash.reason,
        "prepare_steps": [
            {
                "name": step.name,
                "succeeded": step.succeeded,
                "exit_status": step.exit_status,
                "message": step.message,
            }
            for step in flash.prepare_steps
        ],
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
            for board in flash.boards
        ],
    }


def _report(
    ip: str,
    config: AppConfig,
    *,
    axis: int,
    preview_only: bool,
    steps: list[Step],
    plan: UpgradePlan | None,
    flash: FlashSession | None,
    reboot: RebootOutcome | None,
    verification: dict[str, Any] | None,
    writes_performed: bool,
    exit_code: int,
) -> dict[str, Any]:
    """汇总为可序列化报告。"""
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "mode": "preview" if preview_only else "single-axis",
        "axis": axis,
        "enabled_items": [item.value for item in config.common.enabled_items],
        "target_versions": {
            item.value: config.target_for(item).normalized for item in config.common.enabled_items
        },
        "writes_performed": writes_performed,
        "exit_code": exit_code,
        "steps": [step.as_dict() for step in steps],
        "plan": None if plan is None else _plan_summary(plan),
        "flash": None if flash is None else _flash_summary(flash),
        "reboot": None
        if reboot is None
        else {
            "attempted": reboot.attempted,
            "ready": reboot.ready,
            "waited_s": round(reboot.waited_s, 3),
            "connection_dropped": reboot.connection_dropped,
            "reason": reboot.reason,
        },
        "verification": verification,
        "notes": [
            "This script flashes exactly one servo board; the production ServoUpgrader "
            "still flashes every axis 1..N and is not changed.",
            "Before uploading, ControllerFlashTool reads the per-axis motor enable states; "
            "if any joint is enabled, the flash is refused without touching the device. "
            "Disable the arm from the controller/Studio (motion enable off) while keeping "
            "the controller in its normal state; do not press the emergency stop, because "
            "the controller cannot read servo versions in that state (code 10).",
            "After a successful single-axis flash the controller runs a mixed servo "
            "version set; follow up with the full 7-axis upgrade or flash this axis back.",
            "On flashing failure the tool stops the device without retry, further axes, "
            "or automatic reboot; the operator should reboot the controller manually "
            "(which restores the joint driver and services) and hard-reboot if that fails.",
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
        "axis_versions": [
            {"axis": entry.axis, "version": entry.version.normalized}
            for entry in item.axis_versions
        ],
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
    print(f"H18 Servo 单轴烧写联调：{report['ip']}")
    print(f"配置：{report['config_path']}")
    print(f"模式：{'只读预览' if report['mode'] == 'preview' else '单轴实际烧写'}")
    print(f"目标轴：{report['axis']}")
    print(f"目标版本：{report['target_versions']}")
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
        print("本次已执行单轴烧写；成功后会按生产语义重启一次并复检所选轴。")
    else:
        print("未执行任何烧写（未加锁、未上传、未烧写、未重启）。")
    if report["exit_code"] != 0:
        print(
            "提示：若烧写失败，不要继续烧剩余关节；先由操作员手动重启控制器，"
            "控制器启动会自动恢复关节驱动和服务；仍不行再硬重启。"
        )


def build_parser() -> argparse.ArgumentParser:
    """构造参数解析器；默认值指向 H18 测试台。"""
    parser = argparse.ArgumentParser(
        description="H18 Servo 单轴烧写；实际执行会写驱动板并重启一次。",
    )
    parser.add_argument(
        "--ip",
        default=DEFAULT_H18_IP,
        help=f"控制器 IP（默认 {DEFAULT_H18_IP}）",
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_H18_CONFIG_PATH,
        help=f"配置文件（默认 {DEFAULT_H18_CONFIG_PATH}，只启用 servo）",
    )
    parser.add_argument(
        "--axis",
        type=int,
        default=DEFAULT_AXIS,
        help=f"要烧写的关节轴号，1..N（默认 {DEFAULT_AXIS}）",
    )
    parser.add_argument(
        "--confirm-version",
        help="实际烧写时必填；必须等于配置中的 servo 目标版本",
    )
    parser.add_argument(
        "--allow-servo-write",
        action="store_true",
        help="确认已获维护窗口授权，允许烧写驱动板；缺少此参数时拒绝执行",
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


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.preview_only:
        if not args.allow_servo_write:
            print(
                "error: refusing to flash a servo board without --allow-servo-write; "
                "this script requires an approved maintenance window",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)
        if not args.ack_platform_recovery:
            print(
                "error: refusing to flash without --ack-platform-recovery; confirm that a "
                "failed flash will be recovered by manually rebooting the controller, and "
                "hard-rebooting if that does not restore the joint driver and services (H23)",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)
        if args.confirm_version is None:
            print(
                "error: --confirm-version is required when flashing a servo board",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)

    try:
        config = load_config(args.config)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    config = servo_only_config(config)
    try:
        configured_target = config.target_for(_SERVO)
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
                f"configured servo target {configured_target.raw!r}",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)

    if args.axis < 1:
        print(f"error: --axis must be >= 1, got {args.axis}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        if args.preview_only:
            report = execute(args.ip, config, axis=args.axis, preview_only=True)
        else:
            cancellation = CancellationService()
            with cancellation.install_sigint_handler() as token:
                report = execute(
                    args.ip,
                    config,
                    axis=args.axis,
                    allow_servo_write=True,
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
