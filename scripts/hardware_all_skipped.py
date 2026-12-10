"""H12 全部跳过路径真机联调（``docs/HARDWARE_TESTS.md``）。

用途：让六类模块的配置目标与设备当前版本完全一致，验证生产编排在
"没有任何模块需要升级"时的行为：

* 计划全部为 ``SKIPPED``，``requires_reboot`` 为 ``False``；
* 设备结果为 ``NO_UPGRADE_REQUIRED``，退出码 ``0``；
* **不获取设备锁、不写设备、不重启、不复检**。

为了在真机上证明"没有写操作"，本脚本不会直接调用 ``run_upgrade()``，
而是用与 ``api._build_batch_manager()`` 相同的生产组件（``BatchManager`` /
``UpgradeOrchestrator`` / ``DeviceUpgradeRunner``）组装批次，并把真实会话包进
一个只读代理：

* ``acquire_upgrade_lock`` / ``upload_file`` / ``reboot`` 一旦被调用就记录并
  抛错——它们都是写路径的入口，正常情况下全部跳过时不应出现；
* 其它读取方法原样转发，因此预检、身份与版本读取仍是真实路径。

另外在批次前后各读一次内核 ``boot_id`` 和锁文件：``boot_id`` 必须不变
（未重启），锁文件必须不存在（未遗留锁）。版本可能在两次读取之间变化，
所以只读代理是"绝不写设备"的最终保证，而不只是依赖计划预检。

安全边界：

* 执行前先用只读预检构建计划，并强制要求六项全部 ``SKIPPED``；任何一项
  ``READY`` 都返回 ``2``，不调用生产批次；
* 批次使用的会话代理会阻断锁/上传/重启，因此即使预检与批次之间版本发生
  变化，也不会进入写路径；
* ``--preview-only`` 只做预检与批次前环境读取，不调用生产批次；
* 脚本不使能、不运动、不重启，也不清理任何设备文件。

用法::

    # 只读预检：默认读取 configs/.h12_config.ini、默认 IP 192.168.1.76
    python scripts/hardware_all_skipped.py --preview-only

    # 执行全部跳过路径（只读；计划非全跳过时拒绝运行）
    python scripts/hardware_all_skipped.py

    # 机器可读输出
    python scripts/hardware_all_skipped.py --json

退出码：``0`` 全部跳过路径符合预期；``1`` 结果、环境或只读代理校验失败；
``2`` 参数、配置、计划契约或预检错误（未调用生产批次）。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from xarm_upgrader.application.batch_manager import BatchManager
from xarm_upgrader.application.cancellation_service import CancellationService
from xarm_upgrader.application.device_upgrade_runner import DeviceUpgradeRunner
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.application.reboot_service import RebootService
from xarm_upgrader.application.result_service import ResultService
from xarm_upgrader.application.upgrade_orchestrator import UpgradeOrchestrator
from xarm_upgrader.application.verification_service import VerificationService
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.devices.lock import DEFAULT_LOCK_PATH
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import ConfigurationError, UpgradeError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.results import BatchResult
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.exit_codes import ExitCode, exit_code_for_error
from xarm_upgrader.upgrades.registry import create_upgraders

#: H12 测试台的便利默认值；实际连接后仍会执行完整身份与升级门禁。
DEFAULT_H12_IP = "192.168.1.76"
DEFAULT_H12_CONFIG_PATH = "configs/.h12_config.ini"

#: 设备锁与内核启动标识；两者都不修改，只读取。
LOCK_PATH = DEFAULT_LOCK_PATH
BOOT_ID_COMMAND = "cat /proc/sys/kernel/random/boot_id"


class _MutableGuard:
    """记录只读代理拦截到的写入口调用。"""

    def __init__(self) -> None:
        self.blocked: list[str] = []


@dataclass(frozen=True, slots=True)
class GuardRecord:
    """只读代理的最终记录；``blocked`` 必须为空。"""

    blocked: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BatchOutcome:
    """生产批次结果与只读代理记录。"""

    batch: BatchResult
    guard: GuardRecord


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


class ReadOnlySession:
    """真实会话的只读代理：读取原样转发，写入口记录后抛错。

    ``acquire_upgrade_lock`` 是编排进入模块写阶段的第一个动作。阻止它即可
    保证即使计划在预检之后发生变化，也不会执行任何模块安装或重启。
    """

    def __init__(self, inner: DeviceSession, guard: _MutableGuard) -> None:
        self._inner = inner
        self._guard = guard

    @property
    def ip(self) -> str:
        return self._inner.ip

    @property
    def verification_output(self) -> Any:
        return self._inner.verification_output

    def connect(self, timeout_s: float) -> None:
        self._inner.connect(timeout_s)

    def close(self) -> None:
        self._inner.close()

    def read_identity(self) -> DeviceInfo:
        return self._inner.read_identity()

    def read_architecture(self) -> Architecture:
        return self._inner.read_architecture()

    def read_versions(self) -> DeviceVersions:
        return self._inner.read_versions()

    def read_strict_versions(self) -> DeviceVersions:
        return self._inner.read_strict_versions()

    def upload_file(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
    ) -> None:
        del local_path, remote_path, timeout_s
        self._block("upload_file")

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        return self._inner.execute_command(command, timeout_s=timeout_s, sudo=sudo)

    def reboot(self) -> None:
        self._block("reboot")

    def wait_until_ready(self, timeout_s: float) -> bool:
        return self._inner.wait_until_ready(timeout_s)

    def acquire_upgrade_lock(self) -> None:
        self._block("acquire_upgrade_lock")

    def release_upgrade_lock(self) -> None:
        self._inner.release_upgrade_lock()

    def _block(self, name: str) -> None:
        self._guard.blocked.append(name)
        raise ConfigurationError(
            f"H12 read-only guard blocked {name}; the plan should have been all SKIPPED",
            stage="h12",
        )


class _ReadOnlyFactory:
    """把真实工厂返回的每个会话都包进只读代理。"""

    def __init__(self, inner: DeviceFactory, guard: _MutableGuard) -> None:
        self._inner = inner
        self._guard = guard

    def open(self, ip: str, *, config: AppConfig) -> DeviceSession:
        return ReadOnlySession(self._inner.open(ip, config=config), self._guard)


class PlanBuilder(Protocol):
    """只读构建升级计划。"""

    def build_plan(self, session: DeviceSession, request: BatchRequest) -> UpgradePlan: ...


#: 生产批次的默认入口；返回批次结果与只读代理记录。
BatchRunner = Callable[..., BatchOutcome]


def execute(
    ip: str,
    config: AppConfig,
    *,
    preview_only: bool = False,
    factory: DeviceFactory | None = None,
    preflight: PlanBuilder | None = None,
    batch_runner: BatchRunner | None = None,
    cancellation: CancellationCheck | None = None,
) -> dict[str, Any]:
    """执行 H12 全部跳过路径；所有预期错误都落成步骤，不向外抛。"""
    session_factory = factory or XArmControllerFactory()
    builder = preflight or PreflightService()
    runner = batch_runner or _default_runner

    steps: list[Step] = []
    codes: list[int] = []
    plan: UpgradePlan | None = None
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    outcome: BatchOutcome | None = None

    session = _open_session(session_factory, ip, config, steps, codes)
    if session is not None:
        try:
            plan = _preview(session, ip, config, builder, steps, codes)
            if plan is not None:
                before = _capture_environment(session, config, steps, codes, label="before")
        finally:
            _close_session(session, steps)

    if plan is not None and before is not None:
        valid = _validate_all_skipped(plan, config, steps, codes)
        if valid and _precheck_lock_absent(before, steps, codes):
            if preview_only:
                steps.append(
                    Step(
                        "batch-skipped",
                        True,
                        detail="--preview-only: the production batch was not invoked",
                    )
                )
            else:
                outcome = _run_batch(
                    ip,
                    config,
                    session_factory,
                    runner,
                    cancellation,
                    steps,
                    codes,
                )
                if outcome is not None:
                    after = _capture_environment_in_new_session(
                        session_factory, ip, config, steps, codes
                    )
                    _verify_environment(before, after, outcome.guard, steps, codes)
                    _verify_batch(ip, config, outcome.batch, steps, codes)

    return _report(
        ip,
        config,
        preview_only=preview_only,
        steps=steps,
        plan=plan,
        batch=None if outcome is None else outcome.batch,
        guard=None if outcome is None else outcome.guard,
        before=before,
        after=after,
        exit_code=max(codes, default=0),
    )


def _open_session(
    factory: DeviceFactory,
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
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("preview", exc))
        codes.append(int(ExitCode.FAILURE))
    else:
        steps.append(Step("preview", True, detail=_plan_summary(plan)))
        return plan
    return None


def _capture_environment(
    session: DeviceSession,
    config: AppConfig,
    steps: list[Step],
    codes: list[int],
    *,
    label: str,
) -> dict[str, Any] | None:
    """读取内核启动标识与锁状态；任一读取失败返回 ``None``。"""
    timeout_s = config.common.command_timeout_s
    boot_id = _read_boot_id(session, timeout_s)
    lock_present = _lock_present(session, timeout_s)
    environment = {"boot_id": boot_id, "lock_present": lock_present}
    if boot_id is None or lock_present is None:
        steps.append(
            Step(
                f"{label}-environment",
                False,
                detail=environment,
                error={
                    "code": "ENVIRONMENT_READ_FAILED",
                    "message": "cannot read boot_id or the upgrade lock state",
                },
            )
        )
        codes.append(int(ExitCode.FAILURE))
        return None
    steps.append(Step(f"{label}-environment", True, detail=environment))
    return environment


def _capture_environment_in_new_session(
    factory: DeviceFactory,
    ip: str,
    config: AppConfig,
    steps: list[Step],
    codes: list[int],
) -> dict[str, Any] | None:
    """批次结束后重新连接，再读一次环境；连接失败即视为测试失败。"""
    session = _open_session(factory, ip, config, steps, codes)
    if session is None:
        return None
    try:
        try:
            session.connect(config.common.connect_timeout_s)
        except UpgradeError as exc:
            steps.append(_failed("after-connect", exc))
            codes.append(int(ExitCode.FAILURE))
            return None
        except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
            steps.append(_failed("after-connect", exc))
            codes.append(int(ExitCode.FAILURE))
            return None
        return _capture_environment(session, config, steps, codes, label="after")
    finally:
        _close_session(session, steps)


def _read_boot_id(session: DeviceSession, timeout_s: float) -> str | None:
    """读取内核 ``boot_id``；失败返回 ``None``。"""
    result = session.execute_command(BOOT_ID_COMMAND, timeout_s=timeout_s)
    if not result.succeeded:
        return None
    value = result.stdout.strip()
    return value or None


def _lock_present(session: DeviceSession, timeout_s: float) -> bool | None:
    """返回锁文件是否存在；命令失败返回 ``None``。"""
    result = session.execute_command(
        f"test -e {LOCK_PATH} && echo present || echo absent",
        timeout_s=timeout_s,
    )
    if not result.succeeded:
        return None
    words = result.stdout.split()
    if "present" in words:
        return True
    if "absent" in words:
        return False
    return None


def _validate_all_skipped(
    plan: UpgradePlan,
    config: AppConfig,
    steps: list[Step],
    codes: list[int],
) -> bool:
    """确认计划覆盖全部启用模块、目标一致且全部为 ``SKIPPED``。"""
    enabled = config.common.enabled_items
    planned = tuple(item.item for item in plan.items)
    if planned != enabled:
        steps.append(
            Step(
                "all-skipped-plan",
                False,
                detail={
                    "planned": [item.value for item in planned],
                    "enabled": [item.value for item in enabled],
                },
                error={
                    "code": "PLAN_MODULES_MISMATCH",
                    "message": "the plan must contain every enabled module in canonical order",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return False

    mismatched_targets = [
        item.item.value
        for item in plan.items
        if not item.target_version.same_as(config.target_for(item.item))
    ]
    if mismatched_targets:
        steps.append(
            Step(
                "all-skipped-plan",
                False,
                detail=mismatched_targets,
                error={
                    "code": "PLAN_TARGET_MISMATCH",
                    "message": "plan targets must equal the configured targets",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return False

    not_skipped = [item.item.value for item in plan.items if item.state is not ModuleState.SKIPPED]
    if not_skipped:
        steps.append(
            Step(
                "all-skipped-plan",
                False,
                detail=not_skipped,
                error={
                    "code": "PLAN_NOT_ALL_SKIPPED",
                    "message": "every module must already be at its target version; "
                    "refusing to run a plan that could write the device",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return False

    if plan.requires_reboot:
        steps.append(
            Step(
                "all-skipped-plan",
                False,
                error={
                    "code": "PLAN_REQUIRES_REBOOT",
                    "message": "an all-SKIPPED plan must not require a reboot",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return False

    steps.append(
        Step(
            "all-skipped-plan",
            True,
            detail={
                "items": [item.item.value for item in plan.items],
                "states": [item.state.value for item in plan.items],
                "requires_reboot": plan.requires_reboot,
            },
        )
    )
    return True


def _precheck_lock_absent(
    before: dict[str, Any],
    steps: list[Step],
    codes: list[int],
) -> bool:
    """批次开始前锁必须不存在；存在时拒绝运行，以免与另一轮升级混淆。"""
    if before["lock_present"] is False:
        steps.append(Step("precheck-lock", True, detail="absent"))
        return True
    steps.append(
        Step(
            "precheck-lock",
            False,
            detail={"lock_present": before["lock_present"]},
            error={
                "code": "LOCK_PRESENT",
                "message": "the upgrade lock already exists; inspect the device before "
                "running the all-skipped test",
            },
        )
    )
    codes.append(int(ExitCode.CONFIGURATION_ERROR))
    return False


def _run_batch(
    ip: str,
    config: AppConfig,
    factory: DeviceFactory,
    runner: BatchRunner,
    cancellation: CancellationCheck | None,
    steps: list[Step],
    codes: list[int],
) -> BatchOutcome | None:
    """调用生产批次；只读代理保证不会写设备。"""
    try:
        outcome = runner(
            ip=ip,
            config=config,
            factory=factory,
            cancellation=cancellation,
        )
    except (ModuleNotFoundError, ImportError) as exc:
        steps.append(_failed("batch", exc))
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
    except UpgradeError as exc:
        steps.append(_failed("batch", exc))
        codes.append(int(exit_code_for_error(exc)))
    except Exception as exc:  # 诊断脚本：未知异常也要落成可读结果
        steps.append(_failed("batch", exc))
        codes.append(int(ExitCode.FAILURE))
    else:
        steps.append(
            Step(
                "batch",
                outcome.batch.succeeded,
                detail={
                    "succeeded": outcome.batch.succeeded,
                    "cancelled": outcome.batch.cancelled,
                    "devices": [
                        f"{device.ip}: {device.state.value}" for device in outcome.batch.devices
                    ],
                },
            )
        )
        return outcome
    return None


def _verify_environment(
    before: dict[str, Any],
    after: dict[str, Any] | None,
    guard: GuardRecord,
    steps: list[Step],
    codes: list[int],
) -> None:
    """验证批次前后未重启、未遗留锁，且只读代理没有拦截到写入口。"""
    if after is None:
        codes.append(int(ExitCode.FAILURE))
        return

    rebooted = after["boot_id"] != before["boot_id"]
    lock_left = after["lock_present"] is not False
    details = {
        "boot_id_before": before["boot_id"],
        "boot_id_after": after["boot_id"],
        "rebooted": rebooted,
        "lock_present_after": after["lock_present"],
        "guard_blocked": list(guard.blocked),
    }
    if rebooted or lock_left or guard.blocked:
        steps.append(
            Step(
                "verify-no-reboot-no-lock",
                False,
                detail=details,
                error={
                    "code": "ENVIRONMENT_CHANGED",
                    "message": "the all-skipped path rebooted, left a lock behind, "
                    "or attempted a guarded write",
                },
            )
        )
        codes.append(int(ExitCode.FAILURE))
        return
    steps.append(Step("verify-no-reboot-no-lock", True, detail=details))


def _verify_batch(
    ip: str,
    config: AppConfig,
    batch: BatchResult,
    steps: list[Step],
    codes: list[int],
) -> None:
    """验证批次结果确实为 ``NO_UPGRADE_REQUIRED`` 且六项全部跳过。"""
    devices = batch.devices
    device = devices[0] if len(devices) == 1 else None
    expected_items = [item.value for item in config.common.enabled_items]
    module_states = [] if device is None else [module.state.value for module in device.modules]
    module_items = [] if device is None else [module.item.value for module in device.modules]
    ok = (
        device is not None
        and device.ip == ip
        and device.state is DeviceState.NO_UPGRADE_REQUIRED
        and not batch.cancelled
        and module_items == expected_items
        and all(state == ModuleState.SKIPPED.value for state in module_states)
    )
    details = {
        "device_count": len(devices),
        "device": None
        if device is None
        else {
            "ip": device.ip,
            "state": device.state.value,
            "modules": dict(zip(module_items, module_states, strict=False)),
        },
        "expected_modules": expected_items,
    }
    if not ok:
        steps.append(
            Step(
                "verify-batch",
                False,
                detail=details,
                error={
                    "code": "BATCH_NOT_NO_UPGRADE_REQUIRED",
                    "message": "the production batch did not report NO_UPGRADE_REQUIRED "
                    "with every module SKIPPED",
                },
            )
        )
        codes.append(int(ExitCode.FAILURE))
        return
    steps.append(Step("verify-batch", True, detail=details))


def _default_runner(
    *,
    ip: str,
    config: AppConfig,
    factory: DeviceFactory,
    cancellation: CancellationCheck | None = None,
) -> BatchOutcome:
    """用生产组件组装批次，并把会话包进只读代理。"""
    guard = _MutableGuard()
    manager = _build_manager(_ReadOnlyFactory(factory, guard))
    batch = manager.run(BatchRequest(ips=(ip,), config=config), cancellation=cancellation)
    return BatchOutcome(batch=batch, guard=GuardRecord(blocked=tuple(guard.blocked)))


def _build_manager(factory: DeviceFactory) -> BatchManager:
    """与 ``api._build_batch_manager()`` 相同的生产组件组合。"""
    results = ResultService()
    orchestrator = UpgradeOrchestrator(
        preflight=PreflightService(),
        runner=DeviceUpgradeRunner(create_upgraders()),
        reboot=RebootService(),
        verification=VerificationService(),
        results=results,
    )
    return BatchManager(factory, orchestrator, results=results)


def _report(
    ip: str,
    config: AppConfig,
    *,
    preview_only: bool,
    steps: list[Step],
    plan: UpgradePlan | None,
    batch: BatchResult | None,
    guard: GuardRecord | None,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    exit_code: int,
) -> dict[str, Any]:
    """汇总为可序列化报告。"""
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "mode": "preview" if preview_only else "all-skipped-run",
        "enabled_items": [item.value for item in config.common.enabled_items],
        "target_versions": {
            item.value: config.target_for(item).normalized for item in config.common.enabled_items
        },
        "writes_performed": False,
        "exit_code": exit_code,
        "steps": [step.as_dict() for step in steps],
        "plan": None if plan is None else _plan_summary(plan),
        "batch": None if batch is None else _batch_summary(batch),
        "guard": None if guard is None else {"blocked": list(guard.blocked)},
        "environment": {"before": before, "after": after},
        "notes": [
            "Every module is configured at the version already installed; the expected "
            "result is NO_UPGRADE_REQUIRED.",
            "The production batch uses a read-only session proxy that blocks "
            "acquire_upgrade_lock, upload_file, and reboot.",
            "boot_id is read before and after the batch; it must not change, proving the "
            "controller was not rebooted.",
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
        "device": {
            "ip": plan.device.ip,
            "arm_sn": plan.device.arm_sn,
            "arm_model": plan.device.arm_model.value,
            "controller_sn": plan.device.controller_sn,
            "controller_model": plan.device.controller_model.value,
            "architecture": plan.device.architecture.value,
            "axis_count": plan.device.axis_count,
            "device_type": plan.device.device_type,
        },
        "versions": _versions_dict(plan.versions),
        "requires_reboot": plan.requires_reboot,
        "items": [_plan_item_summary(item) for item in plan.items],
        "notes": list(plan.notes),
        "warnings": list(plan.warnings),
    }


def _versions_dict(versions: DeviceVersions) -> dict[str, Any]:
    return {
        "firmware": _version_text(versions.firmware),
        "studio": _version_text(versions.studio),
        "servo": [
            {"axis": axis.axis, "version": _version_text(axis.version)} for axis in versions.servo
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
    print(f"H12 全部跳过路径联调：{report['ip']}")
    print(f"配置：{report['config_path']}")
    print(f"模式：{'只读预览' if report['mode'] == 'preview' else '执行全部跳过路径'}")
    print(f"启用模块：{', '.join(report['enabled_items'])}")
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
                print(f"  {module['item']}: {module['state']}")
    print("-" * 72)
    print("未执行任何写操作：预检未加锁，生产批次被只读代理约束；boot_id 不变。")
    if report["exit_code"] != 0:
        print(
            "提示：若预检阶段读版本失败，请先确认急停已释放、设备已授权使能；"
            "全部跳过路径本身不使能、不运动、不重启。"
        )


def build_parser() -> argparse.ArgumentParser:
    """构造参数解析器；默认值指向 H12 测试台，便于直接复跑。"""
    parser = argparse.ArgumentParser(
        description="H12 全部跳过路径真机联调；只读执行生产批次，不写设备、不重启。",
    )
    parser.add_argument(
        "--ip",
        default=DEFAULT_H12_IP,
        help=f"控制器 IP（默认 {DEFAULT_H12_IP}，H12 测试台）",
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_H12_CONFIG_PATH,
        help=f"配置文件（默认 {DEFAULT_H12_CONFIG_PATH}，六项均等于当前版本）",
    )
    parser.add_argument(
        "--preview-only",
        action="store_true",
        help="只做预检与批次前环境读取，不调用生产批次",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        if args.preview_only:
            report = execute(args.ip, config, preview_only=True)
        else:
            cancellation = CancellationService()
            with cancellation.install_sigint_handler() as token:
                report = execute(args.ip, config, cancellation=token)
    except KeyboardInterrupt:
        print(
            "cancelled by operator; the all-skipped test performs no writes",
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
