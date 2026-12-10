"""Exception hierarchy with stable error codes.

Messages are human-readable and may change; automation must inspect
``UpgradeError.code`` rather than parsing strings.
"""

from __future__ import annotations

from xarm_upgrader.domain.enums.errors import ErrorCode


class UpgradeAbort(Exception):
    """一次预期中止：设备/环境失败，或操作员取消。

    这里刻意把两类结果做成**兄弟**类，而不是让 ``UpgradeCancelled`` 继承
    ``UpgradeError``：

    * ``UpgradeError``：确实出了问题，设备或批次应记为失败；
    * ``UpgradeCancelled``：操作员在安全边界要求停止，不是设备故障。

    若取消属于 ``UpgradeError``，任何 ``except UpgradeError`` 都可能按捕获
    顺序把 Ctrl+C 误判为设备失败。分开后，只有显式捕获
    ``UpgradeCancelled``（或 ``UpgradeAbort``）的处理路径才会接收取消。

    ``code`` 默认是类属性，但允许实例覆盖：``ModuleInstallError`` 需要保留
    底层模块的真实错误码（见该类说明）。因此这里不声明为 ``ClassVar``。
    """

    code: ErrorCode = ErrorCode.INTERNAL_ERROR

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


class UpgradeError(UpgradeAbort):
    """Base class for every expected tool failure."""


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


class ModuleInstallError(UpgradeError):
    """A module install failed inside a device run.

    模块安装失败的**具体原因**由 ``InstallReport.error_code`` 携带（固件失败是
    ``FIRMWARE_INSTALL_FAILED``，烧写失败是 ``FLASH_PROTOCOL_FAILED``……）。
    本异常的 ``code`` 因此是**实例属性**：保留原始错误码，而不是把它统一
    压成 ``MODULE_INSTALL_FAILED``，否则批次汇总就分不清是哪种失败。

    ``item`` 记录是哪个模块失败；没有它，批次结果只能说"这台设备失败了"。
    """

    code = ErrorCode.MODULE_INSTALL_FAILED

    def __init__(
        self,
        message: str,
        *,
        item: object,
        error_code: ErrorCode | None,
        stage: str | None = None,
        cause: BaseException | None = None,
    ) -> None:
        super().__init__(message, stage=stage, cause=cause)
        self.item = item
        self.code = error_code or ErrorCode.MODULE_INSTALL_FAILED


class VerificationError(UpgradeError):
    """Post-upgrade versions did not match the plan."""

    code = ErrorCode.VERIFICATION_FAILED


class StateTransitionError(UpgradeError):
    """An illegal device or module state transition was attempted."""

    code = ErrorCode.STATE_TRANSITION_INVALID


class UpgradeCancelled(UpgradeAbort):
    """操作员在安全边界取消了批次。

    这不是设备失败：``ResultService`` 必须把它映射为 ``STOPPED``，而不是
    ``FAILED``。与 ``UpgradeError`` 是兄弟类，原因见 ``UpgradeAbort``。
    """

    code = ErrorCode.UPGRADE_CANCELLED


class UpgradeNotImplementedError(UpgradeError):
    """A feature intentionally not available in the current phase."""

    code = ErrorCode.NOT_IMPLEMENTED
