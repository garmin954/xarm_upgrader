"""带稳定错误码的异常体系。

消息面向人类且可能变化；自动化必须检查 ``UpgradeError.code``，不得解析字符串。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from xarm_upgrader.domain.enums.errors import ErrorCode

if TYPE_CHECKING:
    from xarm_upgrader.domain.models.device import DeviceInfo


class UpgradeAbort(Exception):
    """一次预期中止：设备/环境失败，或操作员取消。

    ``UpgradeError`` 与 ``UpgradeCancelled`` 刻意做成兄弟类：取消不是设备
    故障，若继承 ``UpgradeError``，``except UpgradeError`` 可能按捕获顺序把
    Ctrl+C 误判为失败。``code`` 默认是类属性，但允许实例覆盖
    （``ModuleInstallError`` 需保留底层错误码），因此不声明为 ``ClassVar``。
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
        #: 预检读取身份后失败时附带，供设备结果回填身份；尚未读取时为 ``None``。
        self.device: DeviceInfo | None = None

    def __str__(self) -> str:
        if self.stage:
            return f"{self.message} (stage: {self.stage})"
        return self.message


class UpgradeError(UpgradeAbort):
    """所有预期工具失败的基类。"""


class ConfigurationError(UpgradeError):
    """配置文件、选项或目标输入无效。"""

    code = ErrorCode.CONFIGURATION_INVALID


class ResourceValidationError(UpgradeError):
    """必需的本地资源缺失、不可读或不安全。"""

    code = ErrorCode.RESOURCE_INVALID


class ConnectionError(UpgradeError):
    """无法连接或重新连接控制器。"""

    code = ErrorCode.CONNECTION_FAILED


class DeviceIdentityError(UpgradeError):
    """SN、机型、控制器型号或轴信息无效。"""

    code = ErrorCode.DEVICE_IDENTITY_INVALID


class DeviceReadError(UpgradeError):
    """设备端取值无法读取或无法理解。"""

    code = ErrorCode.DEVICE_READ_FAILED


class DeviceControlError(UpgradeError):
    """设备端控制操作失败，或未满足临时控制的安全前置条件。"""

    code = ErrorCode.DEVICE_CONTROL_FAILED


class ArchitectureMismatchError(DeviceIdentityError):
    """SSH 与 SDK 的架构探测结果不一致，或包与架构不匹配。"""

    code = ErrorCode.ARCHITECTURE_MISMATCH


class DeviceBusyError(UpgradeError):
    """另一个升级器持有设备锁。"""

    code = ErrorCode.DEVICE_BUSY


class VersionPolicyError(UpgradeError):
    """安装该版本会违反版本策略。"""

    code = ErrorCode.VERSION_POLICY_VIOLATION


class VersionParseError(VersionPolicyError):
    """版本字符串无法规范化。"""

    code = ErrorCode.VERSION_PARSE_FAILED


class PackageResolutionError(UpgradeError):
    """没有包或有多于一个包匹配请求。"""

    code = ErrorCode.PACKAGE_RESOLUTION_FAILED


class RemoteCommandError(UpgradeError):
    """远端命令失败或超时。"""

    code = ErrorCode.REMOTE_COMMAND_FAILED


class TransferError(UpgradeError):
    """文件传输失败或被截断。"""

    code = ErrorCode.TRANSFER_FAILED


class FlashProtocolError(UpgradeError):
    """驱动烧写操作失败或结果不明确。"""

    code = ErrorCode.FLASH_PROTOCOL_FAILED


class ModuleInstallError(UpgradeError):
    """设备运行中某个模块安装失败。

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
    """升级后版本与计划不一致。"""

    code = ErrorCode.VERIFICATION_FAILED


class StateTransitionError(UpgradeError):
    """尝试了非法的设备或模块状态转换。"""

    code = ErrorCode.STATE_TRANSITION_INVALID


class UpgradeCancelled(UpgradeAbort):
    """操作员在安全边界取消了批次。

    这不是设备失败：``ResultService`` 必须把它映射为 ``STOPPED``，而不是
    ``FAILED``。与 ``UpgradeError`` 是兄弟类，原因见 ``UpgradeAbort``。
    """

    code = ErrorCode.UPGRADE_CANCELLED
