"""Exception hierarchy with stable error codes.

Messages are human-readable and may change; automation must inspect
``UpgradeError.code`` rather than parsing strings.
"""

from __future__ import annotations

from typing import ClassVar

from xarm_upgrader.domain.enums.errors import ErrorCode


class UpgradeError(Exception):
    """Base class for every expected tool failure."""

    code: ClassVar[ErrorCode] = ErrorCode.INTERNAL_ERROR

    def __init__(
        self,
        message: str,
        *,
        stage: str | None = None,
        cause: BaseException | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.stage = stage
        self.cause = cause

    def __str__(self) -> str:
        if self.stage:
            return f"{self.message} (stage: {self.stage})"
        return self.message


class ConfigurationError(UpgradeError):
    """Invalid configuration file, option, or target input."""

    code = ErrorCode.CONFIGURATION_INVALID


class ResourceValidationError(UpgradeError):
    """A required local resource is missing, unreadable, or unsafe."""

    code = ErrorCode.RESOURCE_INVALID


class ConnectionError(UpgradeError):
    """A controller could not be reached or reconnected."""

    code = ErrorCode.CONNECTION_FAILED


class DeviceIdentityError(UpgradeError):
    """SN, model, controller model, or axis information is invalid."""

    code = ErrorCode.DEVICE_IDENTITY_INVALID


class DeviceReadError(UpgradeError):
    """A device-side value could not be read or was not understood."""

    code = ErrorCode.DEVICE_READ_FAILED


class ArchitectureMismatchError(DeviceIdentityError):
    """SSH and SDK architecture probes disagree, or the package does not fit."""

    code = ErrorCode.ARCHITECTURE_MISMATCH


class DeviceBusyError(UpgradeError):
    """Another upgrader holds the device lock."""

    code = ErrorCode.DEVICE_BUSY


class VersionPolicyError(UpgradeError):
    """Installing this version would violate the version policy."""

    code = ErrorCode.VERSION_POLICY_VIOLATION


class VersionParseError(VersionPolicyError):
    """A version string could not be normalised."""

    code = ErrorCode.VERSION_PARSE_FAILED


class PackageResolutionError(UpgradeError):
    """No package, or more than one package, matches the request."""

    code = ErrorCode.PACKAGE_RESOLUTION_FAILED


class RemoteCommandError(UpgradeError):
    """A remote command failed or timed out."""

    code = ErrorCode.REMOTE_COMMAND_FAILED


class TransferError(UpgradeError):
    """A file transfer failed or was truncated."""

    code = ErrorCode.TRANSFER_FAILED


class FlashProtocolError(UpgradeError):
    """A driver flash operation failed or its result was ambiguous."""

    code = ErrorCode.FLASH_PROTOCOL_FAILED


class VerificationError(UpgradeError):
    """Post-upgrade versions did not match the plan."""

    code = ErrorCode.VERIFICATION_FAILED


class StateTransitionError(UpgradeError):
    """An illegal device or module state transition was attempted."""

    code = ErrorCode.STATE_TRANSITION_INVALID


class UpgradeCancelled(UpgradeError):
    """The operator cancelled the batch at a safe boundary."""

    code = ErrorCode.UPGRADE_CANCELLED


class UpgradeNotImplementedError(UpgradeError):
    """A feature intentionally not available in the current phase."""

    code = ErrorCode.NOT_IMPLEMENTED
