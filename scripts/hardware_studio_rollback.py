"""H8 Studio 失败回滚真机联调（``docs/HARDWARE_TESTS.md``）。

用途：在不破坏现网 Studio 的前提下，真机验证 ``StudioInstaller`` 的失败
回滚分支。当前 H8 安装已成功，正常路径不会触发回滚；本脚本在
``backup_software`` 之后注入一次可恢复的失败，迫使生产安装器执行
``rm -rf software`` → ``mv software-bak software`` → ``chown``。

注入方式：在安装前把 ``/home/uf/install_studio.sh`` 建成一个**目录**。
生产安装器的顺序是：

```text
stop_studio -> upload_package -> backup_software
            -> upload_script -> run_install -> verify_key_files
```

目录会让 ``upload_script`` 的 SFTP 上传失败，位置正好在备份之后、安装
之前，因此一定会进入回滚分支。测试结束后脚本用 ``rmdir`` 删除该目录，
不使用 ``rm -rf``。

安全边界：

* 实际执行必须同时提供 ``--allow-rollback-test`` 与 ``--confirm-version``，
  且确认值必须等于配置中的 studio 目标；缺少任一参数返回 ``2``；
* ``--preview-only`` 只读检查：计划必须为 ``READY``、``software-bak`` 不
  存在、``install_studio.sh`` 不存在、关键文件大小可读；不创建目录、不调用
  生产编排；
* 只在内存中启用 studio，配置文件不修改；
* 失败后不自动重启、不自动恢复、不删除 ``software-bak``；如果回滚失败，
  备份必须保留，由操作员按现场步骤恢复；
* 测试会停止 Studio 进程，回滚只恢复文件、不重启服务；测试完成后必须由
  操作员**人工重启**控制器，再跑只读 smoke 复检。

用法::

    # 只读预览：默认读取 configs/.h8_rollback_config.ini、默认 IP 192.168.1.76
    python scripts/hardware_studio_rollback.py --preview-only

    # 实际注入并验证回滚
    python scripts/hardware_studio_rollback.py --confirm-version 2.8.2 --allow-rollback-test

    # 机器可读输出
    python scripts/hardware_studio_rollback.py --confirm-version 2.8.2 --allow-rollback-test --json

退出码：``0`` 回滚验证通过（或预览通过）；``1`` 注入后未按预期失败、回滚
未恢复原文件、清理失败或执行异常；``2`` 参数、配置、预检或计划契约错误
（未创建注入目录、未执行写操作）。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from xarm_upgrader.api import run_upgrade
from xarm_upgrader.application.cancellation_service import CancellationService
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.preflight_service import PreflightService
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
from xarm_upgrader.exit_codes import ExitCode, exit_code_for_error
from xarm_upgrader.upgrades.studio.package import KEY_FILES

#: 本脚本唯一允许执行的模块。
_STUDIO = UpgradeItemType.STUDIO

#: H8 回滚测试台的便利默认值；实际连接后仍会执行完整身份与升级门禁。
DEFAULT_H8_ROLLBACK_IP = "192.168.1.76"
DEFAULT_H8_ROLLBACK_CONFIG_PATH = "configs/.h8_rollback_config.ini"

#: 注入用路径与生产安装器常量保持一致。
REMOTE_SCRIPT_PATH = "/home/uf/install_studio.sh"
REMOTE_SOFTWARE_DIR = "/home/uf/.UFACTORY/xarm/software"
REMOTE_BACKUP_DIR = "/home/uf/.UFACTORY/xarm/software-bak"


class SessionFactory(Protocol):
    """打开一个尚未连接的设备会话。"""

    def open(self, ip: str, *, config: AppConfig) -> DeviceSession: ...


class PlanBuilder(Protocol):
    """只读构建升级计划。"""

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
    allow_rollback_test: bool = False,
    factory: SessionFactory | None = None,
    preflight: PlanBuilder | None = None,
    upgrade_runner: Runner | None = None,
    cancellation: CancellationCheck | None = None,
) -> dict[str, Any]:
    """预览或执行一次“备份后失败 → 自动回滚”的真机测试。

    所有预期错误都落成 ``Step``，不向调用方抛出；``exit_code`` 取各阶段
    错误码的最大值（``2`` 优先于 ``1``）。
    """
    session_factory = factory or XArmControllerFactory()
    builder = preflight or PreflightService()
    runner = upgrade_runner or _default_runner

    steps: list[Step] = []
    codes: list[int] = []
    plan: UpgradePlan | None = None
    batch: BatchResult | None = None
    rollback: dict[str, Any] | None = None
    writes_performed = False
    blocker_created = False

    session = _open_session(session_factory, ip, config, steps, codes)
    try:
        if session is not None:
            plan = _preview(session, ip, config, builder, steps, codes)
            if plan is not None:
                item = _validate_plan(plan, config, preview_only, allow_rollback_test, steps, codes)
                if item is not None:
                    baseline = _precheck(session, config, steps)
                    if baseline is None:
                        codes.append(int(ExitCode.CONFIGURATION_ERROR))
                    elif preview_only:
                        steps.append(
                            Step(
                                "rollback-test-skipped",
                                True,
                                detail="--preview-only: no blocker, no write, no upgrade",
                            )
                        )
                    elif not allow_rollback_test:
                        steps.append(
                            Step(
                                "rollback-test-skipped",
                                True,
                                detail="--allow-rollback-test is required to inject a failure",
                            )
                        )
                        codes.append(int(ExitCode.CONFIGURATION_ERROR))
                    else:
                        writes_performed = True
                        blocker_created = _create_blocker(session, config, steps)
                        if blocker_created:
                            batch = _install(ip, config, runner, cancellation, steps, codes)
                            rollback = _verify_rollback(
                                session,
                                config,
                                baseline,
                                batch,
                                steps,
                            )
                            if not rollback["ok"]:
                                codes.append(int(ExitCode.FAILURE))
                        else:
                            codes.append(int(ExitCode.FAILURE))
    finally:
        if blocker_created and session is not None and not _cleanup_blocker(session, config, steps):
            codes.append(int(ExitCode.FAILURE))
        if session is not None:
            _close_session(session, steps)

    return _report(
        ip,
        config,
        preview_only=preview_only,
        steps=steps,
        plan=plan,
        batch=batch,
        rollback=rollback,
        writes_performed=writes_performed,
        exit_code=max(codes, default=0),
    )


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
    preview_only: bool,
    allow_rollback_test: bool,
    steps: list[Step],
    codes: list[int],
) -> UpgradeItem | None:
    """确认计划只有 Studio 一项且为 ``READY``，目标与配置一致。"""
    item_names = [planned.item.value for planned in plan.items]
    if len(plan.items) != 1 or plan.items[0].item is not _STUDIO:
        steps.append(
            Step(
                "studio-ready-plan",
                False,
                detail=item_names,
                error={
                    "code": "PLAN_NOT_STUDIO_ONLY",
                    "message": "the in-memory plan must contain exactly one studio item",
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
                "studio-ready-plan",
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

    if item.state is not ModuleState.READY:
        # SKIPPED 等状态没有可注入的安装动作，不能用于回滚测试。
        steps.append(
            Step(
                "studio-ready-plan",
                False,
                detail=item.state.value,
                error={
                    "code": "STUDIO_NOT_READY",
                    "message": "the studio item must be READY; choose a target version "
                    "different from the current one",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))
        return None

    detail = _plan_item_summary(item)
    detail["preview_only"] = preview_only
    detail["allow_rollback_test"] = allow_rollback_test
    steps.append(Step("studio-ready-plan", True, detail=detail))
    return item


def _precheck(
    session: DeviceSession,
    config: AppConfig,
    steps: list[Step],
) -> dict[str, int] | None:
    """检查回滚测试前置条件，并记录安装前关键文件大小。

    返回 ``None`` 表示前置条件不满足；调用方不得创建注入目录。
    """
    timeout_s = config.common.command_timeout_s

    backup = _path_exists(session, REMOTE_BACKUP_DIR, timeout_s)
    if backup is None:
        steps.append(_precheck_failed("precheck-backup", "cannot inspect software-bak"))
        return None
    if backup:
        steps.append(
            _precheck_failed(
                "precheck-backup",
                "software-bak already exists; inspect it and remove it manually first",
            )
        )
        return None
    steps.append(Step("precheck-backup", True, detail="absent"))

    script = _path_exists(session, REMOTE_SCRIPT_PATH, timeout_s)
    if script is None:
        steps.append(_precheck_failed("precheck-script-path", "cannot inspect install_studio.sh"))
        return None
    if script:
        steps.append(
            _precheck_failed(
                "precheck-script-path",
                "install_studio.sh already exists; remove it manually first",
            )
        )
        return None
    steps.append(Step("precheck-script-path", True, detail="absent"))

    sizes = _read_key_sizes(session, timeout_s)
    if sizes is None:
        steps.append(
            _precheck_failed(
                "baseline-key-files",
                f"cannot read key file sizes under {REMOTE_SOFTWARE_DIR}",
            )
        )
        return None
    steps.append(Step("baseline-key-files", True, detail=sizes))
    return sizes


def _precheck_failed(name: str, message: str) -> Step:
    return Step(
        name,
        False,
        error={"code": "RESTORE_BASELINE_MISSING", "message": message},
    )


def _create_blocker(
    session: DeviceSession,
    config: AppConfig,
    steps: list[Step],
) -> bool:
    """把远端安装脚本路径建成目录，令备份后的上传步骤失败。"""
    result = session.execute_command(
        f"mkdir {REMOTE_SCRIPT_PATH}",
        timeout_s=config.common.command_timeout_s,
    )
    if not result.succeeded:
        steps.append(
            Step(
                "inject-blocker",
                False,
                detail=REMOTE_SCRIPT_PATH,
                error={
                    "code": "BLOCKER_INJECTION_FAILED",
                    "message": _output_preview(result),
                },
            )
        )
        return False
    steps.append(
        Step(
            "inject-blocker",
            True,
            detail={
                "path": REMOTE_SCRIPT_PATH,
                "kind": "directory",
                "purpose": "fail upload_script after software-bak is created",
            },
        )
    )
    return True


def _install(
    ip: str,
    config: AppConfig,
    runner: Runner,
    cancellation: CancellationCheck | None,
    steps: list[Step],
    codes: list[int],
) -> BatchResult | None:
    """调用生产编排执行一次注定失败的 Studio 安装。"""
    try:
        batch = runner(ips=(ip,), config=config, cancellation=cancellation)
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
        # 预期失败由 ``_verify_rollback`` 判定，不把批次失败码直接带入退出码：
        # 回滚验证通过时本脚本应返回 0。
        steps.append(
            Step(
                "install",
                not batch.succeeded,
                detail={
                    "succeeded": batch.succeeded,
                    "cancelled": batch.cancelled,
                    "devices": [f"{device.ip}: {device.state.value}" for device in batch.devices],
                },
            )
        )
        return batch
    return None


def _verify_rollback(
    session: DeviceSession,
    config: AppConfig,
    baseline: dict[str, int],
    batch: BatchResult | None,
    steps: list[Step],
) -> dict[str, Any]:
    """验证注入失败确实来自备份后上传，且回滚恢复了原软件目录。"""
    timeout_s = config.common.command_timeout_s
    result: dict[str, Any] = {
        "ok": False,
        "batch_failed": False,
        "failure_stage_match": False,
        "backup_absent": False,
        "software_exists": False,
        "key_files_match": False,
        "baseline_sizes": baseline,
        "restored_sizes": None,
        "message": None,
    }

    if batch is None:
        result["message"] = "the production runner did not return a batch result"
        steps.append(_verify_failed(result))
        return result

    result["batch_failed"] = not batch.succeeded
    failure_message = _failure_message(batch)
    result["failure_stage_match"] = "install_studio.sh" in failure_message
    result["message"] = failure_message or None

    try:
        backup = _path_exists(session, REMOTE_BACKUP_DIR, timeout_s)
        software = _path_exists(session, REMOTE_SOFTWARE_DIR, timeout_s)
        restored = _read_key_sizes(session, timeout_s)
    except UpgradeError as exc:
        result["message"] = str(exc)
        steps.append(_verify_failed(result))
        return result

    result["backup_absent"] = backup is False
    result["software_exists"] = software is True
    result["restored_sizes"] = restored
    result["key_files_match"] = restored is not None and restored == baseline
    result["ok"] = all(
        (
            result["batch_failed"],
            result["failure_stage_match"],
            result["backup_absent"],
            result["software_exists"],
            result["key_files_match"],
        )
    )
    if result["ok"]:
        steps.append(Step("verify-rollback", True, detail=result))
    else:
        steps.append(_verify_failed(result))
    return result


def _verify_failed(result: dict[str, Any]) -> Step:
    return Step(
        "verify-rollback",
        False,
        detail=result,
        error={
            "code": "ROLLBACK_NOT_VERIFIED",
            "message": "the injected failure or the automatic rollback did not match expectations",
        },
    )


def _cleanup_blocker(
    session: DeviceSession,
    config: AppConfig,
    steps: list[Step],
) -> bool:
    """删除注入目录；只用 ``rmdir``，不递归删除。"""
    result = session.execute_command(
        f"rmdir {REMOTE_SCRIPT_PATH}",
        timeout_s=config.common.command_timeout_s,
    )
    if not result.succeeded:
        steps.append(
            Step(
                "cleanup-blocker",
                False,
                required=False,
                detail=REMOTE_SCRIPT_PATH,
                error={"code": "BLOCKER_CLEANUP_FAILED", "message": _output_preview(result)},
            )
        )
        return False
    steps.append(Step("cleanup-blocker", True, detail=REMOTE_SCRIPT_PATH))
    return True


def _path_exists(session: DeviceSession, path: str, timeout_s: float) -> bool | None:
    """返回 ``True``/``False``；命令失败返回 ``None``。"""
    result = session.execute_command(
        f"test -e {path} && echo present || echo absent",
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


def _read_key_sizes(session: DeviceSession, timeout_s: float) -> dict[str, int] | None:
    """读取 ``software`` 下关键文件的实际大小；缺失或不可读返回 ``None``。"""
    relative_paths = " ".join(relative for relative, _ in KEY_FILES.values())
    command = (
        f"cd {REMOTE_SOFTWARE_DIR} || exit 2; "
        f"for f in {relative_paths}; do "
        'if [ ! -f "$f" ]; then echo "missing:$f"; exit 3; fi; '
        'echo "$f $(wc -c < "$f")"; '
        "done"
    )
    result = session.execute_command(command, timeout_s=timeout_s)
    if not result.succeeded:
        return None
    sizes: dict[str, int] = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        relative, raw_size = parts
        try:
            sizes[relative] = int(raw_size)
        except ValueError:
            continue
    return sizes if sizes else None


def _failure_message(batch: BatchResult) -> str:
    """从批次结果中拼出失败原因，用于确认失败来自注入点。"""
    parts: list[str] = []
    for device in batch.devices:
        if device.message:
            parts.append(device.message)
        for module in device.modules:
            if module.message:
                parts.append(module.message)
    return "; ".join(parts)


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
    """关闭会话；关闭失败只记录，不影响已完成的验证结果。"""
    try:
        session.close()
    except Exception as exc:  # 诊断脚本：关闭异常不掩盖验证结果
        steps.append(Step("close", False, required=False, error=_error(exc)))
    else:
        steps.append(Step("close", True))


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
    rollback: dict[str, Any] | None,
    writes_performed: bool,
    exit_code: int,
) -> dict[str, Any]:
    """汇总为可序列化报告。"""
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "mode": "preview" if preview_only else "rollback-test",
        "enabled_items": [item.value for item in config.common.enabled_items],
        "target_versions": {
            item.value: config.target_for(item).normalized for item in config.common.enabled_items
        },
        "writes_performed": writes_performed,
        "exit_code": exit_code,
        "steps": [step.as_dict() for step in steps],
        "plan": None if plan is None else _plan_summary(plan),
        "batch": None if batch is None else _batch_summary(batch),
        "rollback": rollback,
        "notes": [
            "The failure is injected after backup_software by pre-creating "
            f"{REMOTE_SCRIPT_PATH} as a directory.",
            "The tool never reboots after this failure. Reboot the controller manually "
            "to restart Studio, then run the read-only smoke check.",
            "If the rollback failed, software-bak is the recovery point; do not delete it.",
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
                "modules": [
                    {
                        "item": module.item.value,
                        "state": module.state.value,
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


def _output_preview(result: Any) -> str:
    """截断命令输出，避免报告过长。"""
    text = (result.stderr or result.stdout).strip()
    return text[:400] if text else "<no output>"


def _failed(name: str, exc: BaseException) -> Step:
    return Step(name, False, error=_error(exc))


def _error(exc: BaseException) -> dict[str, str]:
    """把异常转成稳定的机器可读错误。"""
    code = getattr(exc, "code", None)
    value = getattr(code, "value", type(exc).__name__)
    return {"code": str(value), "message": str(exc)}


def _print_human(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"H8 Studio 失败回滚联调：{report['ip']}")
    print(f"配置：{report['config_path']}")
    print(f"模式：{'只读预览' if report['mode'] == 'preview' else '注入并验证回滚'}")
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
        print(f"批次成功：{batch['succeeded']}；取消：{batch['cancelled']}")
        for device in batch["devices"]:
            print(f"{device['ip']}: {device['state']}")
            if device["message"]:
                print(f"  message: {device['message']}")
    if report["rollback"] is not None:
        rollback = report["rollback"]
        print("-" * 72)
        print(f"回滚验证：{'通过' if rollback['ok'] else '失败'}")
        for key in (
            "batch_failed",
            "failure_stage_match",
            "backup_absent",
            "software_exists",
            "key_files_match",
        ):
            print(f"  {key}: {rollback[key]}")
    print("-" * 72)
    if report["writes_performed"]:
        print("本次已注入失败并调用生产编排；失败路径不会自动重启或自动恢复。")
        print("下一步：人工重启控制器，再运行 hardware_smoke.py --strict 复检 Studio。")
    else:
        print("未执行任何写操作（未创建注入目录、未加锁、未上传、未安装、未重启）。")
    if report["exit_code"] != 0:
        print("提示：若回滚验证失败，software-bak 会保留；不要删除它，按现场步骤人工恢复。")


def build_parser() -> argparse.ArgumentParser:
    """构造参数解析器；默认值指向 H8 回滚测试台。"""
    parser = argparse.ArgumentParser(
        description="H8 Studio 失败回滚真机联调；会注入失败并停止 Studio 进程。",
    )
    parser.add_argument(
        "--ip",
        default=DEFAULT_H8_ROLLBACK_IP,
        help=f"控制器 IP（默认 {DEFAULT_H8_ROLLBACK_IP}）",
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_H8_ROLLBACK_CONFIG_PATH,
        help=f"配置文件（默认 {DEFAULT_H8_ROLLBACK_CONFIG_PATH}，只启用 studio）",
    )
    parser.add_argument(
        "--confirm-version",
        help="实际测试时必填；必须等于配置中的 studio 目标版本",
    )
    parser.add_argument(
        "--allow-rollback-test",
        action="store_true",
        help="确认已获维护窗口授权，允许注入失败并触发回滚；缺少此参数时拒绝执行",
    )
    parser.add_argument(
        "--preview-only",
        action="store_true",
        help="只做只读预检，不创建注入目录、不调用编排、不重启",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.preview_only and not args.allow_rollback_test:
        print(
            "error: refusing to inject a rollback test without --allow-rollback-test; "
            "this script stops Studio and requires an approved maintenance window",
            file=sys.stderr,
        )
        return int(ExitCode.CONFIGURATION_ERROR)
    if not args.preview_only and args.confirm_version is None:
        print(
            "error: --confirm-version is required when running the rollback test",
            file=sys.stderr,
        )
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        config = load_config(args.config)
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
            report = execute(args.ip, config, preview_only=True)
        else:
            cancellation = CancellationService()
            with cancellation.install_sigint_handler() as token:
                report = execute(
                    args.ip,
                    config,
                    allow_rollback_test=True,
                    cancellation=token,
                )
    except KeyboardInterrupt:
        print(
            "cancelled by operator; the injected blocker is removed in the cleanup step",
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
