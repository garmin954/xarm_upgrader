"""实机只读联调（HARDWARE_TESTS.md 的 L0 H1–H5）。

用途：在真机上一次性核对 SSH 认证、架构、身份、六类版本和计划构建，
把 ``docs/protocol-confirmation.md`` 里仍标"待实机"的项变成可复现的输出。

安全边界：

* 只调用读取接口；不获取设备锁、不上传、不执行命令、不重启；
* 不调用 ``clean_error()``、不使能、不运动；
* 不打印密码；密码固定在本项目 ``infrastructure/ssh/credentials.py``，不读环境变量；
* 每项独立捕获异常，单项失败不影响其余项。

用法::

    python scripts/hardware_smoke.py --ip 192.168.1.76
    python scripts/hardware_smoke.py --ip 192.168.1.76 --json --plan
    python scripts/hardware_smoke.py --ip 192.168.1.76 --strict

退出码：必需项全部通过为 0；有必需项失败为 1；配置或依赖错误为 2。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.config.loader import (
    DEFAULT_CONFIG_PATH,
    load_config,
    parse_allow_arm_models,
)
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.exceptions import UpgradeError
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.upgrade import UpgradePlan
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.ports import DeviceSession


class SessionFactory(Protocol):
    def open(self, ip: str, *, config: AppConfig) -> DeviceSession: ...


PlanBuilder = Callable[[DeviceSession, BatchRequest], UpgradePlan]


@dataclass(frozen=True, slots=True)
class Step:
    """一个联调步骤的结果。``required`` 决定它是否影响退出码。"""

    name: str
    ok: bool
    required: bool = True
    detail: Any = None
    error: dict[str, str] | None = None
    duration_s: float = 0.0
    skipped: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "required": self.required,
            "skipped": self.skipped,
            "duration_s": round(self.duration_s, 3),
            "detail": self.detail,
            "error": self.error,
        }


def probe(
    ip: str,
    config: AppConfig,
    *,
    factory: SessionFactory | None = None,
    include_plan: bool = False,
    plan_builder: PlanBuilder | None = None,
) -> dict[str, Any]:
    """执行只读联调并返回可序列化报告。"""
    session_factory = factory or XArmControllerFactory()
    build = plan_builder or _default_plan_builder
    session = session_factory.open(ip, config=config)

    steps: list[Step] = []
    observed: dict[str, Any] = {
        "identity": None,
        "versions": None,
        "strict_versions": None,
        "plan": None,
    }

    try:
        connect = _run_step(
            "connect",
            lambda: session.connect(config.common.connect_timeout_s),
        )
        steps.append(connect)
        if not connect.ok:
            for name in ("read_architecture", "read_identity", "read_versions"):
                steps.append(_skipped(name, reason="connect failed"))
            steps.append(_skipped("read_strict_versions", reason="connect failed", required=False))
            if include_plan:
                steps.append(_skipped("build_plan", reason="connect failed"))
            return _report(ip, config, steps, observed)

        architecture = _run_step("read_architecture", session.read_architecture)
        steps.append(architecture)

        if architecture.ok:
            identity = _run_step(
                "read_identity",
                session.read_identity,
                serialize=_identity_dict,
            )
            steps.append(identity)
            if identity.ok:
                observed["identity"] = identity.detail
        else:
            steps.append(_skipped("read_identity", reason="read_architecture failed"))

        versions = _run_step(
            "read_versions",
            session.read_versions,
            serialize=_versions_dict,
        )
        steps.append(versions)
        if versions.ok:
            observed["versions"] = versions.detail

        strict = _run_step(
            "read_strict_versions",
            session.read_strict_versions,
            serialize=_versions_dict,
            required=False,
        )
        steps.append(strict)
        if strict.ok:
            observed["strict_versions"] = strict.detail

        if include_plan:
            request = BatchRequest(ips=(ip,), config=config)
            plan = _run_step(
                "build_plan",
                lambda: build(session, request),
                serialize=_plan_dict,
            )
            steps.append(plan)
            if plan.ok:
                observed["plan"] = plan.detail
    finally:
        close = _run_step("close", session.close, required=False)
        steps.append(close)

    return _report(ip, config, steps, observed)


def exit_code(report: dict[str, Any], *, require_strict: bool = False) -> int:
    """必需项全通过为 0；否则 1。依赖错误由 ``main`` 提前返回 2。"""
    if report.get("dependency_error"):
        return 2
    for step in report["steps"]:
        if step["required"] and not step["ok"]:
            return 1
    if require_strict:
        strict = next(
            (step for step in report["steps"] if step["name"] == "read_strict_versions"),
            None,
        )
        if strict is None or not strict["ok"]:
            return 1
    return 0


def _default_plan_builder(session: DeviceSession, request: BatchRequest) -> UpgradePlan:
    return PreflightService().build_plan(session, request)


def _run_step(
    name: str,
    action: Callable[[], Any],
    *,
    serialize: Callable[[Any], Any] | None = None,
    required: bool = True,
) -> Step:
    started = time.monotonic()
    try:
        value = action()
    except UpgradeError as exc:
        return Step(
            name=name,
            ok=False,
            required=required,
            error={"code": exc.code.value, "message": str(exc)},
            duration_s=time.monotonic() - started,
        )
    except Exception as exc:  # 诊断脚本：未知异常也要记录，否则后续步骤全被吞掉
        return Step(
            name=name,
            ok=False,
            required=required,
            error={"code": type(exc).__name__, "message": str(exc)},
            duration_s=time.monotonic() - started,
        )
    try:
        detail = serialize(value) if serialize is not None else value
    except Exception as exc:  # 序列化失败不能掩盖"读取本身成功"
        return Step(
            name=name,
            ok=False,
            required=required,
            error={"code": "SERIALIZATION_ERROR", "message": str(exc)},
            duration_s=time.monotonic() - started,
        )
    return Step(
        name=name,
        ok=True,
        required=required,
        detail=detail,
        duration_s=time.monotonic() - started,
    )


def _skipped(name: str, *, reason: str, required: bool = True) -> Step:
    return Step(
        name=name,
        ok=False,
        required=required,
        skipped=True,
        error={"code": "SKIPPED", "message": f"not attempted: {reason}"},
    )


def _report(
    ip: str,
    config: AppConfig,
    steps: list[Step],
    observed: dict[str, Any],
) -> dict[str, Any]:
    """汇总报告；缺少依赖时让 ``main`` 能返回配置/依赖错误码 2。"""
    dependency_error = any(
        step.error is not None and step.error["code"] in {"ModuleNotFoundError", "ImportError"}
        for step in steps
    )
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "writes_performed": False,
        "dependency_error": dependency_error,
        "steps": [step.as_dict() for step in steps],
        "observed": observed,
    }


def _version_dict(version: Version | None) -> dict[str, Any] | None:
    if version is None:
        return None
    return {
        "raw": version.raw,
        "normalized": version.normalized,
        "parseable": version.is_parseable,
    }


def _identity_dict(device: DeviceInfo) -> dict[str, Any]:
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
        "firmware": _version_dict(versions.firmware),
        "studio": _version_dict(versions.studio),
        "servo": [
            {"axis": axis.axis, "version": _version_dict(axis.version)} for axis in versions.servo
        ],
        "end_io": _version_dict(versions.end_io),
        "safe": _version_dict(versions.safe),
        "pwr": _version_dict(versions.pwr),
    }


def _plan_dict(plan: UpgradePlan) -> dict[str, Any]:
    return {
        "device": _identity_dict(plan.device),
        "requires_reboot": plan.requires_reboot,
        "items": [
            {
                "item": planned.item.value,
                "state": planned.state.value,
                "current_version": _version_dict(planned.current_version),
                "target_version": _version_dict(planned.target_version),
                "package": (
                    None
                    if planned.package is None
                    else {
                        "path": str(planned.package.path),
                        "sha256": planned.package.sha256,
                        "size_bytes": planned.package.size_bytes,
                    }
                ),
                "axis_versions": [
                    {"axis": axis.axis, "version": _version_dict(axis.version)}
                    for axis in planned.axis_versions
                ],
            }
            for planned in plan.items
        ],
        "notes": list(plan.notes),
        "warnings": list(plan.warnings),
    }


def _print_human(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"只读联调：{report['ip']}")
    print("=" * 72)
    for step in report["steps"]:
        marker = "SKIP" if step["skipped"] else ("OK  " if step["ok"] else "FAIL")
        print(f"[{marker}] {step['name']:<22} {step['duration_s']:>7.3f}s")
        if step["error"]:
            print(f"        [{step['error']['code']}] {step['error']['message']}")
    observed = report["observed"]
    if observed["identity"] is not None:
        print("-" * 72)
        print("身份：")
        print(json.dumps(observed["identity"], ensure_ascii=False, indent=2))
    if observed["versions"] is not None:
        print("-" * 72)
        print("版本（宽松读取）：")
        print(json.dumps(observed["versions"], ensure_ascii=False, indent=2))
    if observed["plan"] is not None:
        print("-" * 72)
        print("计划：")
        print(json.dumps(observed["plan"], ensure_ascii=False, indent=2))
    print("-" * 72)
    print("未执行任何写操作（未加锁、未上传、未执行命令、未重启）。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="xArm/DG1000 实机只读联调（HARDWARE_TESTS.md L0 H1–H5）。",
    )
    parser.add_argument("--ip", required=True, help="控制器 IP，例如 192.168.1.76")
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help=f"配置文件（默认 {DEFAULT_CONFIG_PATH}）",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    parser.add_argument(
        "--plan",
        action="store_true",
        help="同时调用 build_plan()（只读，但会解析真实包）",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Studio 严格读取失败也计入退出码",
    )
    parser.add_argument(
        "--allow-arm-model",
        action="append",
        metavar="MODEL",
        help=("临时允许未来 1305 机型参与计划；XF/XI/XS 已正式支持，无需该参数；只影响 --plan"),
    )
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        if args.allow_arm_model:
            config = replace(
                config,
                common=replace(
                    config.common,
                    allow_arm_models=config.common.allow_arm_models
                    | parse_allow_arm_models(args.allow_arm_model),
                ),
            )
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return 2

    try:
        report = probe(args.ip, config, include_plan=args.plan)
    except ModuleNotFoundError as exc:
        print(f"error: 缺少依赖（例如 paramiko 或 xarm SDK）: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        _print_human(report)
    return exit_code(report, require_strict=args.strict)


if __name__ == "__main__":
    raise SystemExit(main())
