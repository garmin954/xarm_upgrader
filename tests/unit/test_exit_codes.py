"""Exit-code mapping tests."""

from __future__ import annotations

import pytest

from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.states import DeviceState
from xarm_upgrader.domain.exceptions import (
    ConfigurationError,
    FlashProtocolError,
    ResourceValidationError,
)
from xarm_upgrader.domain.models.results import BatchResult, DeviceUpgradeResult
from xarm_upgrader.exit_codes import (
    ExitCode,
    exit_code_for_batch,
    exit_code_for_error,
)


@pytest.mark.parametrize(
    "state",
    [DeviceState.SUCCESS, DeviceState.NO_UPGRADE_REQUIRED],
)
def test_success_and_skip_exit_zero(state: DeviceState) -> None:
    result = BatchResult(devices=(DeviceUpgradeResult(ip="192.168.1.10", state=state),))
    assert exit_code_for_batch(result) is ExitCode.SUCCESS


@pytest.mark.parametrize(
    "state",
    [DeviceState.FAILED, DeviceState.BLOCKED, DeviceState.STOPPED],
)
def test_failure_states_exit_one(state: DeviceState) -> None:
    result = BatchResult(
        devices=(
            DeviceUpgradeResult(ip="192.168.1.10", state=DeviceState.SUCCESS),
            DeviceUpgradeResult(ip="192.168.1.11", state=state),
        )
    )
    assert exit_code_for_batch(result) is ExitCode.FAILURE


def test_failed_device_does_not_remove_later_devices_from_summary() -> None:
    """A failure is isolated to its device; later devices stay in the result."""
    failed = DeviceUpgradeResult(
        ip="192.168.1.10",
        state=DeviceState.FAILED,
        error_code=ErrorCode.FLASH_PROTOCOL_FAILED,
    )
    upgraded = DeviceUpgradeResult(ip="192.168.1.11", state=DeviceState.SUCCESS)
    skipped = DeviceUpgradeResult(ip="192.168.1.12", state=DeviceState.NO_UPGRADE_REQUIRED)

    result = BatchResult(devices=(failed, upgraded, skipped))

    assert [device.ip for device in result.devices] == [
        "192.168.1.10",
        "192.168.1.11",
        "192.168.1.12",
    ]
    assert result.failed_devices == (failed,)
    assert result.successful_devices == (upgraded, skipped)
    assert exit_code_for_batch(result) is ExitCode.FAILURE


def test_config_and_resource_errors_exit_two() -> None:
    assert exit_code_for_error(ConfigurationError("bad")) is ExitCode.CONFIGURATION_ERROR
    assert exit_code_for_error(ResourceValidationError("missing")) is ExitCode.CONFIGURATION_ERROR


def test_runtime_errors_exit_one() -> None:
    assert exit_code_for_error(FlashProtocolError("failed")) is ExitCode.FAILURE


def test_exit_codes_are_documented_integers() -> None:
    assert int(ExitCode.SUCCESS) == 0
    assert int(ExitCode.FAILURE) == 1
    assert int(ExitCode.CONFIGURATION_ERROR) == 2
    assert ErrorCode.INTERNAL_ERROR.value == "INTERNAL_ERROR"
