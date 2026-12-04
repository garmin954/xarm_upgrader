"""Application-layer request/session models."""

from __future__ import annotations

from dataclasses import dataclass

from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import UpgradeError
from xarm_upgrader.domain.models.upgrade import InstallReport


@dataclass(frozen=True, slots=True)
class BatchRequest:
    """A validated set of targets and the configuration for this run."""

    ips: tuple[str, ...]
    config: AppConfig


@dataclass(frozen=True, slots=True)
class ModuleRun:
    """One module's execution outcome inside a device run.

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
    failure: UpgradeError | None = None

    @property
    def succeeded(self) -> bool:
        return self.failure is None
