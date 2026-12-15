"""命令行入口：解析参数、打印结果、返回退出码。"""

from __future__ import annotations

import argparse
import sys
import textwrap
from collections.abc import Sequence
from pathlib import Path

from xarm_upgrader._version import __version__
from xarm_upgrader.application.cancellation_service import CancellationService
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.application.reboot_command import RebootCommandResult
from xarm_upgrader.application.unlock_command import UnlockCommandResult
from xarm_upgrader.config.ips import normalize_ip, parse_ip_file
from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import ConfigurationError, UpgradeAbort
from xarm_upgrader.domain.models.lock import LockRecord, LockState
from xarm_upgrader.domain.models.results import (
    BatchResult,
    DeviceUpgradeResult,
    ModuleResult,
)
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.exit_codes import (
    ExitCode,
    exit_code_for_batch,
    exit_code_for_error,
)
from xarm_upgrader.infrastructure.logging import logging_run
from xarm_upgrader.upgrader import XarmUpgrader
from xarm_upgrader.utils.paths import resolve_input_path


def build_parser() -> argparse.ArgumentParser:
    """构建参数解析器，不做任何 I/O。"""
    parser = argparse.ArgumentParser(
        prog="xarm-upgrader",
        description=("Serial, auditable batch upgrader for xArm controllers and driver boards."),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        metavar="PATH",
        help=f"configuration file (default: {DEFAULT_CONFIG_PATH})",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="validate configuration and local resources without connecting to a device",
    )
    mode.add_argument(
        "--reboot",
        action="store_true",
        help=(
            "reboot the controller(s) and wait until they are reachable again; "
            "requires --ip or --ip-file"
        ),
    )
    mode.add_argument(
        "--unlock",
        action="store_true",
        help=(
            "inspect the device lock and interactively confirm removal of a stale "
            "lock left by this client; requires --ip or --ip-file"
        ),
    )
    parser.add_argument(
        "--ip",
        metavar="IP",
        help="controller IP to upgrade or reboot; overrides --ip-file",
    )
    parser.add_argument(
        "--ip-file",
        metavar="PATH",
        help="file containing one IPv4 address per line",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """执行 CLI，返回文档约定的退出码。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        if args.unlock:
            return _run_unlock(config, args.ip, args.ip_file)
        if args.reboot:
            return _run_reboot(config, args.ip, args.ip_file)
        if args.check:
            return _run_check(config, args.ip, args.ip_file)
        with logging_run(config.common.log_dir) as run:
            cancellation = CancellationService(log=run.log_signal)
            with cancellation.install_sigint_handler() as token:
                target_file: str | Path | None = args.ip_file
                if args.ip is None and target_file is None:
                    target_file = config.common.ip_file
                upgrader = XarmUpgrader(
                    ips=[args.ip] if args.ip else None,
                    config=config,
                    log=run.reporter,
                    ip_file=target_file,
                )
                result = upgrader.run(cancellation=token)
        _print_result(result)
        return int(exit_code_for_batch(result))
    except UpgradeAbort as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(exit_code_for_error(exc))


def _run_check(config: AppConfig, ip: str | None, ip_file: str | None) -> int:
    """本地预检：只校验配置与资源，不连接设备。"""
    preflight = PreflightService()
    report = preflight.validate_local_resources(config)
    warnings = list(report.warnings)
    ip_status = _check_targets(config, ip, ip_file, warnings)
    print(f"Configuration: {config.config_path}")
    print("Enabled modules: " + ", ".join(item.value for item in config.common.enabled_items))
    for item in config.common.enabled_items:
        print(f"  {item.value} -> {config.versions.target_for(item).normalized}")
    print(f"Targets: {ip_status}")
    print(f"Local resources: OK ({len(report.checked)} paths checked)")
    if config.common.preflight_co0:
        print(
            "Preflight CO0 assist: enabled "
            "(CO0 high before identity read, reopened, restored; no motion)"
        )
    _print_warnings(warnings)
    print("No device connection was attempted.")
    return int(ExitCode.SUCCESS)


def _run_reboot(config: AppConfig, ip: str | None, ip_file: str | None) -> int:
    """主动重启：只做设备校验和一次 reboot，不执行升级。

    必须显式给出目标，避免仅写 ``--reboot`` 就重启默认 IP 文件中的设备。
    """
    if ip is None and ip_file is None:
        raise ConfigurationError(
            "--reboot requires --ip or --ip-file; refusing to reboot the default "
            "IP file implicitly",
            stage="targets",
        )
    with logging_run(config.common.log_dir) as run:
        cancellation = CancellationService(log=run.log_signal)
        with cancellation.install_sigint_handler() as token:
            upgrader = XarmUpgrader(
                ips=[ip] if ip is not None else None,
                config=config,
                log=run.reporter,
                ip_file=ip_file,
            )
            result = upgrader.reboot(cancellation=token)
    _print_reboot_result(result)
    return 0 if result.succeeded else 1


def _run_unlock(
    config: AppConfig,
    ip: str | None,
    ip_file: str | None,
) -> int:
    """设备锁检查/删除：必须显式给出目标，删除前交互输入 ``remove`` 确认。"""
    if ip is None and ip_file is None:
        raise ConfigurationError(
            "--unlock requires --ip or --ip-file; refusing to inspect or remove "
            "locks on the default IP file implicitly",
            stage="targets",
        )
    with logging_run(config.common.log_dir) as run:
        cancellation = CancellationService(log=run.log_signal)
        with cancellation.install_sigint_handler() as token:
            upgrader = XarmUpgrader(
                ips=[ip] if ip is not None else None,
                config=config,
                log=run.reporter,
                ip_file=ip_file,
            )
            result = upgrader.unlock(
                confirm=_confirm_stale_lock_removal,
                cancellation=token,
            )
    _print_unlock_result(result)
    return 0 if result.succeeded else 1


def _confirm_stale_lock_removal(record: LockRecord) -> bool:
    """打印锁记录并要求输入 ``remove``；默认回车或非交互环境一律拒绝。"""
    print(
        f"Stale device lock: pid={record.pid}, task={record.task_id}, "
        f"client={record.client_id}, started_at={record.started_at}"
    )
    try:
        answer = input("Type 'remove' to delete this stale lock: ")
    except EOFError:
        print("No input available; the lock was not removed.", file=sys.stderr)
        return False
    if answer.strip().lower() == "remove":
        return True
    print("Confirmation not provided; the lock was not removed.", file=sys.stderr)
    return False


def _print_unlock_result(result: UnlockCommandResult) -> None:
    """打印解锁命令的逐台结果。"""
    total = len(result.devices)
    succeeded = sum(1 for device in result.devices if device.succeeded)
    print("=" * 72)
    print(f"Unlock result: {succeeded}/{total} controller(s) clear")
    if result.cancelled:
        print("  the unlock command was cancelled by the operator")
    print("=" * 72)
    if not result.devices:
        print("\n  no controllers were processed")
    for device in result.devices:
        if device.removed:
            state = "REMOVED"
        elif device.lock_state is LockState.ABSENT:
            state = "ABSENT"
        elif device.lock_state is not None:
            state = device.lock_state.value.upper()
        else:
            state = "ERROR"
        print(f"  {device.ip}: {state}")
        if device.message:
            print(
                textwrap.fill(
                    device.message,
                    width=88,
                    initial_indent="    detail: ",
                    subsequent_indent=" " * 12,
                )
            )
    if result.warnings:
        print("\nWarnings:")
        for warning in result.warnings:
            print(f"  - {warning}")


def _print_reboot_result(result: RebootCommandResult) -> None:
    """打印主动重启的逐台结果。"""
    total = len(result.devices)
    ready = len(result.ready_devices)
    separator = "=" * 72

    print(separator)
    print(f"Reboot result: {ready}/{total} controller(s) reachable")
    if result.cancelled:
        print(
            "  the reboot command was cancelled by the operator; remaining devices were not started"
        )
    print(separator)

    if not result.devices:
        print("\n  no controllers were processed")
    for device in result.devices:
        state = "READY" if device.succeeded else "NOT READY"
        duration = f" ({device.waited_s:.1f}s)" if device.waited_s else ""
        print(f"  {device.ip}: {state}{duration}")
        if device.message:
            print(
                textwrap.fill(
                    device.message,
                    width=88,
                    initial_indent="    reason: ",
                    subsequent_indent=" " * 12,
                )
            )
    if result.warnings:
        print("\nWarnings:")
        for warning in result.warnings:
            print(f"  - {warning}")


def _check_targets(
    config: AppConfig,
    ip: str | None,
    ip_file: str | None,
    warnings: list[str],
) -> str:
    """解析目标来源，并把异常情况记入 warnings。"""
    if ip is not None:
        normalized = normalize_ip(ip)
        if ip_file is not None:
            warnings.append("--ip was provided; --ip-file is ignored")
        return f"{normalized} (from --ip)"
    if ip_file is not None:
        path = resolve_input_path(config.root, ip_file)
        ips = parse_ip_file(path)
        if not ips:
            warnings.append(f"IP file contains no active addresses: {path}")
        return f"{len(ips)} address(es) from {path}"
    path = config.common.ip_file
    if not path.exists():
        warnings.append(f"default IP file does not exist: {path}")
        return f"not checked (missing {path})"
    ips = parse_ip_file(path)
    if not ips:
        warnings.append(f"default IP file contains no active addresses: {path}")
    return f"{len(ips)} address(es) from {path}"


def _print_warnings(warnings: list[str]) -> None:
    """打印告警列表；为空时什么都不输出。"""
    if not warnings:
        return
    print("Warnings:")
    for warning in warnings:
        print(f"  - {warning}")


def _print_result(result: BatchResult) -> None:
    """打印批次、设备和模块的分层结果。"""
    total = len(result.devices)
    failed = len(result.failed_devices)
    duration = result.duration_s
    duration_text = f", {duration:.1f}s total" if duration is not None else ""
    separator = "=" * 72

    print(separator)
    print(f"Batch result: {total - failed}/{total} device(s) successful{duration_text}")
    if result.cancelled:
        print("  the batch was cancelled by the operator; remaining devices were not started")
    print(separator)

    if not result.devices:
        print("\n  no devices were processed")
    for device in result.devices:
        _print_device_result(device)

    if result.warnings:
        print("\nWarnings:")
        for warning in result.warnings:
            print(f"  - {warning}")


def _print_device_result(device: DeviceUpgradeResult) -> None:
    """打印一台设备的最终状态、模块明细和失败原因。"""
    duration = device.duration_s
    duration_text = f" ({duration:.1f}s)" if duration is not None else ""
    print(f"\n  {device.ip}: {device.state.value}{duration_text}")
    if not device.modules:
        print("    modules: not available (no plan was built)")
    for module in device.modules:
        print(f"    {_module_line(module)}")
    if device.message:
        label = (
            "reason"
            if device.state in (DeviceState.FAILED, DeviceState.BLOCKED, DeviceState.STOPPED)
            else "note"
        )
        print(
            textwrap.fill(
                device.message,
                width=88,
                initial_indent=f"    {label}: ",
                subsequent_indent=" " * (4 + len(label) + 2),
            )
        )


#: 模块行固定列宽；版本列按 ``2.7.110`` 这类最长常见格式留足宽度。
_MODULE_NAME_WIDTH = 8
_MODULE_STATE_WIDTH = 9
_MODULE_VERSION_WIDTH = 7


def _module_line(module: ModuleResult) -> str:
    """一列对齐的模块结果行：名称、状态、当前版本、目标版本、附加信息。"""
    current = _format_version(module.current_version)
    target = _format_version(module.target_version)
    detail = _module_detail(module)
    return (
        f"{module.item.value:<{_MODULE_NAME_WIDTH}} "
        f"{module.state.value:<{_MODULE_STATE_WIDTH}} "
        f"{current:<{_MODULE_VERSION_WIDTH}} -> "
        f"{target:<{_MODULE_VERSION_WIDTH}}{detail}"
    ).rstrip()


def _format_version(version: Version | None) -> str:
    """把可选版本格式化成列宽稳定的文本。"""
    return "-" if version is None else version.normalized


def _module_detail(module: ModuleResult) -> str:
    """模块行的附加信息：复检版本优先，其次错误码，最后执行状态。"""
    if module.verified_version is not None:
        return f"  verified {module.verified_version.normalized}"
    if module.error_code is not None:
        return f"  [{module.error_code.value}]"
    if module.state is ModuleState.INSTALLED:
        return "  installed"
    if module.state is ModuleState.PENDING:
        return "  not executed"
    if module.state is ModuleState.STOPPED:
        return "  stopped"
    if module.state is ModuleState.BLOCKED:
        return "  blocked"
    return ""
