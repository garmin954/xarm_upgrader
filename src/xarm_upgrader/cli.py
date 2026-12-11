"""Command-line interface."""

from __future__ import annotations

import argparse
import sys
import textwrap
from collections.abc import Sequence

from xarm_upgrader._version import __version__
from xarm_upgrader.api import reboot_controllers, run_upgrade
from xarm_upgrader.application.cancellation_service import CancellationService
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.application.reboot_command import RebootCommandResult
from xarm_upgrader.config.ips import normalize_ip, parse_ip_file
from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import ConfigurationError, UpgradeAbort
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
from xarm_upgrader.utils.paths import resolve_input_path


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI parser without performing any I/O."""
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
    """Run the CLI and return a documented exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        # 机型例外与预检 CO0 只能通过配置文件显式开启，不提供 CLI 临时开关：
        # 安全例外必须落在可审计的配置里，而不是一次性的命令行参数。
        config = load_config(args.config)
        if args.reboot:
            return _run_reboot(config, args.ip, args.ip_file)
        if args.check:
            return _run_check(config, args.ip, args.ip_file)
        # handler 的生命周期与本次运行绑定；退出 with 时关闭并移除，
        # 不修改全局 logger 的 propagate，也不替换其它 handler。
        with logging_run(config.common.log_dir) as run:
            # Ctrl+C 立即向 stderr 打印等待提示，并同步追加到日志文件；
            # 但仍只设置取消标志。真正的停止发生在应用层定义的安全边界
            # （模块之间、重启之前）。烧写中的远端进程不会被客户端中断。
            cancellation = CancellationService(log=run.log_signal)
            with cancellation.install_sigint_handler() as token:
                result = run_upgrade(
                    ips=[args.ip] if args.ip else None,
                    ip_file=args.ip_file,
                    config=config,
                    cancellation=token,
                    reporter=run.reporter,
                )
        _print_result(result)
        return int(exit_code_for_batch(result))
    except UpgradeAbort as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(exit_code_for_error(exc))


def _run_check(config: AppConfig, ip: str | None, ip_file: str | None) -> int:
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
    """用户主动重启：只做设备校验与唯一一次 reboot，不执行升级。

    要求显式目标，避免只写了 ``--reboot`` 就重启默认 IP 文件里的全部设备。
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
            result = reboot_controllers(
                ips=[ip] if ip is not None else None,
                ip_file=ip_file,
                config=config,
                cancellation=token,
                reporter=run.reporter,
            )
    _print_reboot_result(result)
    return 0 if result.succeeded else 1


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
