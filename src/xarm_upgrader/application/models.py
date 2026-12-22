"""应用层请求与会话数据模型。"""

from __future__ import annotations

from dataclasses import dataclass

from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import UpgradeAbort
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.upgrade import InstallReport


@dataclass(frozen=True, slots=True)
class BatchRequest:
    """已校验的目标 IP 集合与本次运行配置。

    ``skip_controller_reboot`` 只供诊断入口显式跳过最后那次控制器整机重启；
    默认 ``False``，即保持生产流程“全部模块成功后最多重启一次”的行为。
    跳过重启时仍会在当前会话执行最终复检与复检后清理。
    """

    ips: tuple[str, ...]
    config: AppConfig
    skip_controller_reboot: bool = False


@dataclass(frozen=True, slots=True)
class DeviceSnapshot:
    """一次预检读取到的设备身份与版本快照。

    计划装配只依赖这个快照，不再触碰设备；``warnings`` 是读取阶段已经
    发现、但不阻断计划的异常情况（例如 CO0 辅助已开启、机型由显式配置放宽）。
    """

    device: DeviceInfo
    versions: DeviceVersions
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ModuleRun:
    """设备运行中单个模块的执行结果。

    ``state`` 只使用安装阶段的取值（``SKIPPED`` / ``INSTALLED`` / ``FAILED``）；
    重启复检通过后才由 ``VerificationService`` 提升为 ``VERIFIED``。
    """

    item: UpgradeItemType
    state: ModuleState
    report: InstallReport | None = None


@dataclass(frozen=True, slots=True)
class DeviceUpgradeRun:
    """按固定顺序执行模块后的结果。

    ``failure`` 为 ``None`` 表示全部启用模块都已安装成功（或正常跳过），
    调用方可以进入重启阶段。非空时**不得**重启控制器。
    """

    modules: tuple[ModuleRun, ...]
    failure: UpgradeAbort | None = None

    @property
    def succeeded(self) -> bool:
        return self.failure is None
