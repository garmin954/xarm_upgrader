"""Stable process exit-code semantics shared by the CLI and callers."""

from __future__ import annotations

from enum import IntEnum

from xarm_upgrader.domain.exceptions import (
    ConfigurationError,
    ResourceValidationError,
    UpgradeAbort,
)
from xarm_upgrader.domain.models.results import BatchResult


class ExitCode(IntEnum):
    """Documented CLI exit statuses."""

    SUCCESS = 0
    FAILURE = 1
    CONFIGURATION_ERROR = 2


def exit_code_for_error(error: UpgradeAbort) -> ExitCode:
    """Map a typed tool error or cancellation to the documented exit code."""
    if isinstance(error, (ConfigurationError, ResourceValidationError)):
        return ExitCode.CONFIGURATION_ERROR
    return ExitCode.FAILURE


def exit_code_for_batch(result: BatchResult) -> ExitCode:
    """Return success only when every device succeeded or needed no upgrade."""
    if result.succeeded:
        return ExitCode.SUCCESS
    return ExitCode.FAILURE
