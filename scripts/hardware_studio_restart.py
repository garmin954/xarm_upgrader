"""Studio 进程停止后重新启动，或仅启动 Studio 服务进程联调。

用途：在维护窗口内验证 Studio 服务进程控制，不重启控制器：

* 默认模式：
  1. 本地包校验后连接设备，执行生产预检（架构、身份、版本、包唯一）；
  2. 调用生产 ``StudioService.restart()``：先经 ``stop()`` 停止 Studio 相关
     进程；
  3. 再执行 Studio 包安装后留在设备上的 ``xarm_studio_start.sh`` 重新启动；
  4. 通过 Studio WebSocket ``get_studio_info`` 轮询确认服务恢复且版本未变化。

* ``--start-only`` 模式：
  1. 只连接设备并做架构、身份门禁校验；跳过依赖 Studio 版本的计划/包预检，
     因此适用于 Studio 进程已经停止时的服务恢复；
  2. 调用生产 ``StudioService.start()``，只检查启动脚本、后台启动 Studio
     服务进程并轮询 ``get_studio_info`` 确认启动成功；
  3. 不停止任何进程、不比较版本、不安装包、不处理备份、不修改配置，也不
     重启控制器。

安全边界：

* 默认重启和 ``--start-only`` 实际启动都必须显式传 ``--allow-studio-restart``；
  缺少该参数时拒绝停止或启动进程；
* ``--preview-only`` 只做只读检查：默认模式做本地校验、设备预检和启动脚本
  存在性检查；``--start-only`` 模式只做连接、身份/架构校验和启动脚本检查，
  不停止也不启动任何进程；
* 默认模式启动前检查 ``xarm_studio_start.sh`` 存在；不存在时直接退出，绝不
  先停止 Studio；``StudioService.stop()`` 未确认停止时不继续启动，避免产生
  重复实例；
* 不重启控制器，不调用 ``motion_enable``、``set_mode``、``set_state`` 或任何
  运动接口，不改变机械臂使能状态。

用法::

    # 只读预览
    python scripts/hardware_studio_restart.py --preview-only

    # 实际停止并重新启动 Studio
    python scripts/hardware_studio_restart.py --allow-studio-restart

    # 只启动已安装的 Studio 服务进程并核验启动成功（不停止现有进程）
    python scripts/hardware_studio_restart.py --start-only --allow-studio-restart

    # 机器可读输出
    python scripts/hardware_studio_restart.py --start-only --allow-studio-restart --json

退出码：``0`` 预览通过或停止/启动/复检通过；``1`` 设备预检、停止、启动、
等待服务恢复或版本比对失败；``2`` 参数、配置、本地资源、计划契约或启动
脚本前置条件错误（未执行停止/启动写操作）。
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

from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.ports import DeviceFactory as SessionFactory
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.config.constants import COMMAND_TIMEOUT_S
from xarm_upgrader.config.loader import load_config_text
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.devices.xarm_controller.studio_ws import read_studio_version
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import (
    ArchitectureMismatchError,
    DeviceIdentityError,
    UpgradeError,
)
from xarm_upgrader.domain.models.upgrade import (
    InstallStep,
    UpgradeItem,
    UpgradePlan,
)
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.policies.architecture import ensure_supported_architecture
from xarm_upgrader.domain.policies.identity import ensure_upgrade_supported
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.exit_codes import ExitCode, exit_code_for_error
from xarm_upgrader.probes.report import (
    identity_dict as _identity_dict,
)
from xarm_upgrader.probes.report import (
    plan_item_dict as _plan_item_summary,
)
from xarm_upgrader.probes.report import (
    plan_summary as _plan_summary,
)
from xarm_upgrader.probes.report import version_record as _version_record
from xarm_upgrader.probes.runner import Step
from xarm_upgrader.probes.runner import close_session as _close_session
from xarm_upgrader.probes.runner import error_details as _error
from xarm_upgrader.upgrades.studio import (
    REMOTE_START_LOG,
    REMOTE_START_SCRIPT,
    STUDIO_RESTART_POLL_S,
    STUDIO_RESTART_TIMEOUT_S,
    StudioRestartResult,
    StudioService,
    StudioStartResult,
)

#: 本脚本唯一允许操作的模块。
_STUDIO = UpgradeItemType.STUDIO

#: H8 测试台的便利默认值；实际连接后仍会执行完整身份与升级门禁。
DEFAULT_H8_RESTART_IP = "192.168.1.76"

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

#: 重启后等待 Studio WebSocket 恢复的默认时限。
STUDIO_START_TIMEOUT_S = STUDIO_RESTART_TIMEOUT_S
#: 等待 Studio 恢复的轮询间隔。
STUDIO_START_POLL_S = STUDIO_RESTART_POLL_S
#: 单次 Studio WebSocket 版本读取超时。
STUDIO_READ_TIMEOUT_S = 5.0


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


def studio_only_config(config: AppConfig) -> AppConfig:
    """返回一个只在内存中启用 studio 的配置副本。"""
    if config.common.enabled_items == (_STUDIO,):
        return config
    common = replace(config.common, enabled_items=(_STUDIO,))
    return replace(config, common=common)


def execute(
    ip: str,
    config: AppConfig,
    *,
    preview_only: bool = False,
    allow_studio_restart: bool = False,
    start_only: bool = False,
    factory: SessionFactory | None = None,
    preflight: PlanBuilder | None = None,
    studio_version_reader: Callable[[], Version] | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    start_timeout_s: float = STUDIO_START_TIMEOUT_S,
    start_poll_s: float = STUDIO_START_POLL_S,
) -> dict[str, Any]:
    """预览或执行一次 Studio 进程控制。

    ``start_only`` 为假时执行“停止 Studio → 启动 Studio”并核对版本未变化；
    为真时只启动服务进程并核验 ``get_studio_info`` 可读，不调用停止逻辑、
    不比较版本。所有预期错误都落成 ``Step``，不向调用方抛出；``exit_code``
    取各阶段错误码的最大值（``2`` 优先于 ``1``）。
    """
    session_factory = factory or XArmControllerFactory()
    builder = preflight or PreflightService()
    service = StudioService(
        clock=clock,
        sleep=sleep,
        restart_timeout_s=start_timeout_s,
        restart_poll_s=start_poll_s,
    )
    reader = studio_version_reader or (
        lambda: read_studio_version(
            ip,
            timeout_s=min(STUDIO_READ_TIMEOUT_S, start_timeout_s),
        )
    )

    steps: list[Step] = []
    codes: list[int] = []
    plan: UpgradePlan | None = None
    writes_performed = False
    studio_state: dict[str, Any] = {
        "version_before": None,
        "version_after": None,
        "version_matched": False,
        "started": None,
        "start_pid": None,
        "stop_message": None,
        "waited_s": None,
        "read_attempts": None,
        "succeeded": None,
        "error_code": None,
        "failure_step": None,
    }

    if start_only:
        session = _open_session(session_factory, ip, config, steps, codes)
        if session is not None:
            try:
                if _validate_start_only_gates(session, ip, config, steps, codes):
                    if preview_only:
                        if _check_start_script(session, steps, codes):
                            steps.append(
                                Step(
                                    "studio-start-skipped",
                                    True,
                                    detail="--preview-only: no stop, no start, no reboot",
                                )
                            )
                    elif not allow_studio_restart:
                        steps.append(
                            Step(
                                "studio-start-skipped",
                                True,
                                detail=("--allow-studio-restart is required to start Studio"),
                            )
                        )
                        codes.append(int(ExitCode.CONFIGURATION_ERROR))
                    else:
                        start_result = _start_studio_only(
                            session,
                            service,
                            reader,
                            steps,
                            codes,
                            studio_state,
                        )
                        if start_result is not None:
                            writes_performed = any(
                                step.name == "start_studio" for step in start_result.steps
                            )
            finally:
                _close_session(session, steps)
    elif _validate_local_resources(config, steps, codes):
        session = _open_session(session_factory, ip, config, steps, codes)
        if session is not None:
            try:
                plan = _preview(session, ip, config, builder, steps, codes)
                if plan is not None:
                    item = _validate_plan(plan, config, steps, codes)
                    if item is not None:
                        studio_state["version_before"] = _version_record(plan.versions.studio)
                        if preview_only:
                            if _check_start_script(session, steps, codes):
                                steps.append(
                                    Step(
                                        "studio-restart-skipped",
                                        True,
                                        detail="--preview-only: no stop, no start, no reboot",
                                    )
                                )
                        elif not allow_studio_restart:
                            steps.append(
                                Step(
                                    "studio-restart-skipped",
                                    True,
                                    detail=(
                                        "--allow-studio-restart is required to stop and "
                                        "restart Studio"
                                    ),
                                )
                            )
                            codes.append(int(ExitCode.CONFIGURATION_ERROR))
                        else:
                            writes_performed = True
                            restart_result = _restart_studio(
                                session,
                                service,
                                reader,
                                steps,
                                codes,
                                studio_state,
                            )
                            if restart_result is not None:
                                writes_performed = any(
                                    step.name in ("stop_studio", "start_studio")
                                    for step in restart_result.steps
                                )
            finally:
                _close_session(session, steps)

    return _report(
        ip,
        config,
        preview_only=preview_only,
        start_only=start_only,
        steps=steps,
        plan=plan,
        writes_performed=writes_performed,
        studio=studio_state,
        exit_code=max(codes, default=0),
    )


def _validate_local_resources(
    config: AppConfig,
    steps: list[Step],
    codes: list[int],
) -> bool:
    """本地资源与包校验；失败时不连接设备。"""
    try:
        report = PreflightService().validate_local_resources(config)
    except (ModuleNotFoundError, ImportError) as exc:
        steps.append(_failed("validate-local", exc))
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
    except UpgradeError as exc:
        steps.append(_failed("validate-local", exc))
        codes.append(int(exit_code_for_error(exc)))
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("validate-local", exc))
        codes.append(int(ExitCode.FAILURE))
    else:
        steps.append(
            Step(
                "validate-local",
                True,
                detail={
                    "checked": [str(path) for path in report.checked],
                    "warnings": list(report.warnings),
                },
            )
        )
        return True
    return False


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


def _validate_start_only_gates(
    session: DeviceSession,
    ip: str,
    config: AppConfig,
    steps: list[Step],
    codes: list[int],
) -> bool:
    """仅启动模式的只读门禁：连接设备并校验架构与身份。

    Studio 可能已经停止，无法读取 Studio 版本或构建完整升级计划，因此本
    模式跳过计划与包预检；仍要求 SSH 连接成功、架构在支持范围内、设备身份
    与 SN/机型/控制器/架构校验通过后才能下发启动命令。
    """
    try:
        session.connect(config.common.connect_timeout_s)
    except (ModuleNotFoundError, ImportError) as exc:
        steps.append(_failed("connect", exc))
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return False
    except UpgradeError as exc:
        steps.append(_failed("connect", exc))
        codes.append(int(exit_code_for_error(exc)))
        return False
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("connect", exc))
        codes.append(int(ExitCode.FAILURE))
        return False
    steps.append(Step("connect", True, detail=ip))

    try:
        architecture = ensure_supported_architecture(session.read_architecture())
        device = session.read_identity()
        if device.architecture is not architecture:
            raise ArchitectureMismatchError(
                f"uname -m reports {architecture.value} but the device identity "
                f"reports {device.architecture.value}; refusing to start Studio",
                stage="identity",
            )
        if device.ip != ip:
            raise DeviceIdentityError(
                f"device identity IP {device.ip!r} does not match the session IP {ip!r}",
                stage="identity",
            )
        ensure_upgrade_supported(
            device,
            allowed_arm_models=config.common.allow_arm_models,
        )
    except UpgradeError as exc:
        steps.append(_failed("identity", exc))
        codes.append(int(exit_code_for_error(exc)))
        return False
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("identity", exc))
        codes.append(int(ExitCode.FAILURE))
        return False

    steps.append(Step("identity", True, detail=_identity_dict(device)))
    return True


def _preview(
    session: DeviceSession,
    ip: str,
    config: AppConfig,
    builder: PlanBuilder,
    steps: list[Step],
    codes: list[int],
) -> UpgradePlan | None:
    """调用生产预检构建设备计划；完成身份、版本与包校验。"""
    try:
        plan = builder.build_plan(session, BatchRequest(ips=(ip,), config=config))
    except (ModuleNotFoundError, ImportError) as exc:
        steps.append(_failed("preflight", exc))
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
    except UpgradeError as exc:
        steps.append(_failed("preflight", exc))
        codes.append(int(exit_code_for_error(exc)))
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("preflight", exc))
        codes.append(int(ExitCode.FAILURE))
    else:
        steps.append(Step("preflight", True, detail=_plan_summary(plan)))
        return plan
    return None


def _validate_plan(
    plan: UpgradePlan,
    config: AppConfig,
    steps: list[Step],
    codes: list[int],
) -> UpgradeItem | None:
    """确认计划只包含 studio，且目标与配置一致。"""
    item_names = [planned.item.value for planned in plan.items]
    if len(plan.items) != 1 or plan.items[0].item is not _STUDIO:
        steps.append(
            Step(
                "studio-plan",
                False,
                detail=item_names,
                error={
                    "code": "PLAN_NOT_STUDIO_ONLY",
                    "message": "the plan must contain exactly one studio item",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    item = plan.items[0]
    configured = config.target_for(_STUDIO)
    if not configured.is_parseable or not item.target_version.same_as(configured):
        steps.append(
            Step(
                "studio-plan",
                False,
                detail={
                    "plan_target": item.target_version.normalized,
                    "configured_target": configured.normalized,
                },
                error={
                    "code": "PLAN_TARGET_MISMATCH",
                    "message": "the plan target does not match the configured studio target",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    steps.append(Step("studio-plan", True, detail=_plan_item_summary(item)))
    return item


def _check_start_script(
    session: DeviceSession,
    steps: list[Step],
    codes: list[int],
) -> bool:
    """确认启动脚本存在；缺失时不得先停止 Studio。"""
    try:
        result = session.execute_command(
            f"test -f {REMOTE_START_SCRIPT} && echo present || echo absent",
            timeout_s=COMMAND_TIMEOUT_S,
        )
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("start-script-precheck", exc))
        codes.append(int(ExitCode.FAILURE))
        return False
    words = result.stdout.split()
    if not result.succeeded or "present" not in words:
        detail = {
            "path": REMOTE_START_SCRIPT,
            "exit_status": result.exit_status,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
        }
        steps.append(
            Step(
                "start-script-precheck",
                False,
                detail=detail,
                error={
                    "code": "STUDIO_START_SCRIPT_MISSING",
                    "message": (
                        f"{REMOTE_START_SCRIPT} is missing or unreadable; cannot control Studio"
                    ),
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return False
    steps.append(Step("start-script-precheck", True, detail=REMOTE_START_SCRIPT))
    return True


def _restart_studio(
    session: DeviceSession,
    service: StudioService,
    reader: Callable[[], Version],
    steps: list[Step],
    codes: list[int],
    studio_state: dict[str, Any],
) -> StudioRestartResult | None:
    """调用生产 ``StudioService.restart()`` 并投影报告。"""
    try:
        result = service.restart(
            session,
            command_timeout_s=COMMAND_TIMEOUT_S,
            studio_version_reader=reader,
        )
    except (ModuleNotFoundError, ImportError) as exc:
        steps.append(_failed("restart-studio", exc))
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None
    except UpgradeError as exc:
        steps.append(_failed("restart-studio", exc))
        codes.append(int(exit_code_for_error(exc)))
        return None
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("restart-studio", exc))
        codes.append(int(ExitCode.FAILURE))
        return None

    _append_service_steps(
        result,
        steps=steps,
        codes=codes,
        fallback_code=ErrorCode.STUDIO_RESTART_FAILED,
        fallback_message="Studio restart failed",
    )
    _update_studio_state(studio_state, result)
    return result


def _start_studio_only(
    session: DeviceSession,
    service: StudioService,
    reader: Callable[[], Version],
    steps: list[Step],
    codes: list[int],
    studio_state: dict[str, Any],
) -> StudioStartResult | None:
    """调用生产 ``StudioService.start()`` 仅启动服务并核验启动成功。"""
    try:
        result = service.start(
            session,
            command_timeout_s=COMMAND_TIMEOUT_S,
            studio_version_reader=reader,
        )
    except (ModuleNotFoundError, ImportError) as exc:
        steps.append(_failed("start-studio-only", exc))
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None
    except UpgradeError as exc:
        steps.append(_failed("start-studio-only", exc))
        codes.append(int(exit_code_for_error(exc)))
        return None
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("start-studio-only", exc))
        codes.append(int(ExitCode.FAILURE))
        return None

    _append_service_steps(
        result,
        steps=steps,
        codes=codes,
        fallback_code=ErrorCode.STUDIO_START_COMMAND_FAILED,
        fallback_message="Studio start failed",
    )
    _update_start_state(studio_state, result)
    return result


def _append_service_steps(
    result: StudioRestartResult | StudioStartResult,
    *,
    steps: list[Step],
    codes: list[int],
    fallback_code: ErrorCode,
    fallback_message: str,
) -> None:
    """把服务控制结果里的 ``InstallStep`` 投影为报告步骤与退出码。"""
    failed_code: int | None = None
    error_code = result.error_code or fallback_code
    error_message = result.reason or fallback_message
    for step in result.steps:
        detail = _install_step_detail(step)
        if step.succeeded:
            steps.append(Step(step.name, True, detail=detail))
            continue
        steps.append(
            Step(
                step.name,
                False,
                detail=detail,
                error={
                    "code": error_code.value,
                    "message": result.reason or step.message or error_message,
                },
            )
        )
        if failed_code is None:
            failed_code = (
                int(ExitCode.CONFIGURATION_ERROR)
                if error_code is ErrorCode.STUDIO_START_SCRIPT_MISSING
                else int(ExitCode.FAILURE)
            )
    if failed_code is not None:
        codes.append(failed_code)


def _install_step_detail(step: InstallStep) -> dict[str, Any]:
    detail: dict[str, Any] = {
        "exit_status": step.exit_status,
        "message": step.message,
    }
    if step.name in ("check_start_script", "start_studio"):
        detail["start_script"] = REMOTE_START_SCRIPT
        detail["log_path"] = REMOTE_START_LOG
    return detail


def _update_studio_state(
    studio_state: dict[str, Any],
    result: StudioRestartResult,
) -> None:
    if result.version_before is not None:
        studio_state["version_before"] = _version_record(result.version_before)
    if result.version_after is not None:
        studio_state["version_after"] = _version_record(result.version_after)
    studio_state["version_matched"] = result.version_matched
    studio_state["started"] = None
    studio_state["start_pid"] = result.start_pid
    studio_state["waited_s"] = round(result.waited_s, 3) if result.read_attempts else None
    studio_state["read_attempts"] = result.read_attempts or None
    studio_state["stop_message"] = result.stop_message
    studio_state["succeeded"] = result.succeeded
    studio_state["error_code"] = None if result.error_code is None else result.error_code.value
    studio_state["failure_step"] = result.failure_step


def _update_start_state(
    studio_state: dict[str, Any],
    result: StudioStartResult,
) -> None:
    """投影仅启动模式结果；不伪造版本前后比较或停止信息。"""
    studio_state["version_before"] = None
    if result.version is not None:
        studio_state["version_after"] = _version_record(result.version)
    studio_state["version_matched"] = None
    studio_state["started"] = result.succeeded
    studio_state["start_pid"] = result.start_pid
    studio_state["waited_s"] = round(result.waited_s, 3) if result.read_attempts else None
    studio_state["read_attempts"] = result.read_attempts or None
    studio_state["stop_message"] = None
    studio_state["succeeded"] = result.succeeded
    studio_state["error_code"] = None if result.error_code is None else result.error_code.value
    studio_state["failure_step"] = result.failure_step


def _report(
    ip: str,
    config: AppConfig,
    *,
    preview_only: bool,
    steps: list[Step],
    plan: UpgradePlan | None,
    writes_performed: bool,
    studio: dict[str, Any],
    exit_code: int,
    start_only: bool = False,
) -> dict[str, Any]:
    """汇总为可序列化报告。"""
    if preview_only:
        mode = "preview"
    elif start_only:
        mode = "studio-start"
    else:
        mode = "studio-restart"
    notes = (
        [
            "Start-only mode only starts the installed Studio service process through "
            f"StudioService.start() using {REMOTE_START_SCRIPT} and verifies that "
            "get_studio_info becomes readable.",
            "It does not stop existing processes, install packages, touch backups, "
            "change versions, or reboot the controller.",
            "Because Studio may already be stopped, this mode skips the plan/package/"
            "version preflight but still connects, validates identity/architecture, "
            "and checks the start script before starting.",
            "If start or verification fails, inspect the report and "
            f"{REMOTE_START_LOG} before continuing.",
        ]
        if start_only
        else [
            "Studio is stopped and restarted through StudioService.restart() "
            f"using {REMOTE_START_SCRIPT}.",
            "This diagnostic never reboots the controller and does not touch motion state.",
            "If start or verification fails, Studio may be stopped; inspect the report and "
            f"{REMOTE_START_LOG} before continuing.",
        ]
    )
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "mode": mode,
        "operation": "start-only" if start_only else "restart",
        "enabled_items": [item.value for item in config.common.enabled_items],
        "target_versions": {
            item.value: config.target_for(item).normalized for item in config.common.enabled_items
        },
        "writes_performed": writes_performed,
        "rebooted": False,
        "exit_code": exit_code,
        "steps": [step.as_dict() for step in steps],
        "plan": None if plan is None else _plan_summary(plan),
        "studio": studio,
        "notes": notes,
    }


def _failed(name: str, exc: BaseException) -> Step:
    return Step(name, False, error=_error(exc))


def _print_human(report: dict[str, Any]) -> None:
    operation = report.get("operation", "restart")
    if report["mode"] == "preview":
        mode_text = "只读预览"
    elif operation == "start-only":
        mode_text = "仅启动 Studio"
    else:
        mode_text = "停止后重新启动 Studio"
    title = "Studio 仅启动联调" if operation == "start-only" else "Studio 停止/重新启动联调"
    print("=" * 72)
    print(f"{title}：{report['ip']}")
    print(f"配置：{report['config_path']}")
    print(f"模式：{mode_text}")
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
    print("-" * 72)
    studio = report["studio"]
    if operation == "start-only":
        print(f"Studio 版本：{studio['version_after']}")
        print(f"启动成功：{studio['started']}")
        print(f"启动耗时：{_format_waited_s(studio['waited_s'])}")
        print(f"控制器重启：{'是' if report['rebooted'] else '否'}")
        if report["writes_performed"]:
            print("本次已调用 StudioService.start()；控制器未重启。")
        else:
            print("未执行启动写操作。")
    else:
        print(f"Studio 版本：重启前={studio['version_before']} 重启后={studio['version_after']}")
        print(f"版本一致：{studio['version_matched']}")
        print(f"重启耗时：{_format_waited_s(studio['waited_s'])}")
        print(f"控制器重启：{'是' if report['rebooted'] else '否'}")
        if report["writes_performed"]:
            print("本次已调用 StudioService.restart()；控制器未重启。")
        else:
            print("未执行停止或启动写操作。")
    if report["exit_code"] != 0:
        print(f"提示：若 Studio 未恢复，请查看 {REMOTE_START_LOG}，不要直接重启控制器。")


def _format_waited_s(value: Any) -> str:
    """把轮询等待秒值格式化为输出文本；未进入等待时显示 ``-``。"""
    if value is None:
        return "-"
    return f"{float(value):.1f}s"


def build_parser() -> argparse.ArgumentParser:
    """构造参数解析器；默认值指向 H8 测试台。"""
    parser = argparse.ArgumentParser(
        description="H8 Studio 停止/重新启动或仅启动联调；不重启控制器。",
    )
    parser.add_argument(
        "--ip",
        default=DEFAULT_H8_RESTART_IP,
        help=f"控制器 IP（默认 {DEFAULT_H8_RESTART_IP}）",
    )
    parser.add_argument(
        "--allow-studio-restart",
        action="store_true",
        help="确认已获维护窗口授权，允许停止/启动 Studio 进程；缺少此参数时拒绝执行",
    )
    parser.add_argument(
        "--start-only",
        action="store_true",
        help="只启动已安装的 Studio 服务进程并核验 get_studio_info 可读；不停止现有进程、"
        "不比较版本、不安装包、不处理备份、不重启控制器（仍需 --allow-studio-restart）",
    )
    parser.add_argument(
        "--preview-only",
        action="store_true",
        help="只做只读检查与启动脚本检查，不停止也不启动进程",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.preview_only and not args.allow_studio_restart:
        print(
            "error: refusing to control Studio without --allow-studio-restart; "
            "use --start-only to only start Studio, or omit --start-only to restart it",
            file=sys.stderr,
        )
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        config = _load_config()
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    config = studio_only_config(config)
    report = execute(
        args.ip,
        config,
        preview_only=args.preview_only,
        allow_studio_restart=args.allow_studio_restart,
        start_only=args.start_only,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        _print_human(report)
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
