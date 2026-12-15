"""CLI 共享入口策略：目标、日志生命周期、取消与 XarmUpgrader 调用。"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from xarm_upgrader.application.cancellation_service import (
    CancellationService,
    CancellationToken,
)
from xarm_upgrader.application.preflight_service import LocalResourceReport, PreflightService
from xarm_upgrader.application.reboot_command import RebootCommandResult
from xarm_upgrader.application.unlock_command import (
    LockRemovalConfirmation,
    UnlockCommandResult,
)
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.config.targets import TargetPolicy
from xarm_upgrader.domain.models.results import BatchResult
from xarm_upgrader.infrastructure.logging.run_output import RunOutput
from xarm_upgrader.progress import ProgressReporter
from xarm_upgrader.upgrader import XarmUpgrader


@dataclass(frozen=True, slots=True)
class CheckOutcome:
    """``--check`` 的配置、本地资源报告与目标摘要。"""

    config: AppConfig
    target_status: str
    local_report: LocalResourceReport
    warnings: tuple[str, ...] = ()


@contextmanager
def _operation_output(
    config: AppConfig,
) -> Iterator[tuple[ProgressReporter, CancellationToken]]:
    """打开一次 CLI 操作的输出生命周期与 SIGINT 处理器。"""
    output = RunOutput(config.common.log_dir, base_dir=config.root)
    with output.open() as session:
        cancellation = CancellationService(log=session.log_signal)
        with cancellation.install_sigint_handler() as token:
            yield session.reporter, token


def _upgrader_for_cli(
    config: AppConfig,
    reporter: ProgressReporter,
    *,
    ips: Sequence[str] | str | None,
    ip_file: str | Path | None,
) -> XarmUpgrader:
    return XarmUpgrader(
        ips=ips,
        config=config,
        log=reporter,
        ip_file=ip_file,
    )


def check(
    config_path: str | Path,
    ip: str | None,
    ip_file: str | Path | None,
) -> CheckOutcome:
    """执行本地资源与目标预检，不打开日志 handler 或设备连接。"""
    config = load_config(config_path)
    local_report = PreflightService().validate_local_resources(config)
    target_check = TargetPolicy(config).check(ip, ip_file)
    return CheckOutcome(
        config=config,
        target_status=target_check.status,
        local_report=local_report,
        warnings=(*local_report.warnings, *target_check.warnings),
    )


def run_upgrade(
    config_path: str | Path,
    ip: str | None,
    ip_file: str | Path | None,
) -> BatchResult:
    """执行一次升级批次；未指定目标时使用配置默认 IP 文件。"""
    config = load_config(config_path)
    ips, target_file = TargetPolicy(config).cli_upgrade_sources(ip, ip_file)
    with _operation_output(config) as (reporter, token):
        upgrader = _upgrader_for_cli(
            config,
            reporter,
            ips=ips,
            ip_file=target_file,
        )
        return upgrader.run(cancellation=token)


def reboot(
    config_path: str | Path,
    ip: str | None,
    ip_file: str | Path | None,
) -> RebootCommandResult:
    """主动重启控制器；必须显式给出目标。"""
    config = load_config(config_path)
    TargetPolicy(config).require_explicit_cli_targets(ip, ip_file, command="reboot")
    with _operation_output(config) as (reporter, token):
        upgrader = _upgrader_for_cli(
            config,
            reporter,
            ips=[ip] if ip is not None else None,
            ip_file=ip_file,
        )
        return upgrader.reboot(cancellation=token)


def unlock(
    config_path: str | Path,
    ip: str | None,
    ip_file: str | Path | None,
    *,
    confirm: LockRemovalConfirmation,
) -> UnlockCommandResult:
    """检查或删除设备锁；必须显式给出目标。"""
    config = load_config(config_path)
    TargetPolicy(config).require_explicit_cli_targets(ip, ip_file, command="unlock")
    with _operation_output(config) as (reporter, token):
        upgrader = _upgrader_for_cli(
            config,
            reporter,
            ips=[ip] if ip is not None else None,
            ip_file=ip_file,
        )
        return upgrader.unlock(confirm=confirm, cancellation=token)


__all__ = [
    "CheckOutcome",
    "check",
    "reboot",
    "run_upgrade",
    "unlock",
]
