"""CLI 与调用方共享的稳定退出码语义。"""

from __future__ import annotations

from enum import IntEnum

from xarm_upgrader.domain.exceptions import (
    ConfigurationError,
    ResourceValidationError,
    UpgradeAbort,
)
from xarm_upgrader.domain.models.results import BatchResult


class ExitCode(IntEnum):
    """CLI 退出状态。"""

    SUCCESS = 0
    FAILURE = 1
    CONFIGURATION_ERROR = 2


def exit_code_for_error(error: UpgradeAbort) -> ExitCode:
    """把工具异常映射为约定退出码。"""
    if isinstance(error, (ConfigurationError, ResourceValidationError)):
        return ExitCode.CONFIGURATION_ERROR
    return ExitCode.FAILURE


def exit_code_for_batch(result: BatchResult) -> ExitCode:
    """全部设备成功或无需升级时才返回成功。"""
    if result.succeeded:
        return ExitCode.SUCCESS
    return ExitCode.FAILURE
