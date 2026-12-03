"""Unified upgrader interface and Phase 1 placeholders."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import UpgradeNotImplementedError
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.ports import DeviceSession


class BaseUpgrader(ABC):
    """One module's read/check/install behavior.

    Upgraders do not run the batch loop, reboot the controller, or produce the
    final batch summary.
    """

    item: ClassVar[UpgradeItemType]

    @abstractmethod
    def read_current_version(self, device: DeviceSession) -> Version:
        """Read the current module version from a connected device."""

    @abstractmethod
    def resolve_package(self, context: UpgradeContext) -> Package:
        """Return the unique package matching version, model, and architecture."""

    @abstractmethod
    def install(self, context: UpgradeContext, package: Package) -> InstallReport:
        """Install one module. Must not reboot the whole controller."""


class NotPortedUpgrader(BaseUpgrader):
    """Explicit placeholder for modules ported in Phase 1.5/3/4.

    It raises a typed error instead of attempting guessed device behavior.
    """

    def _pending(self, operation: str) -> UpgradeNotImplementedError:
        return UpgradeNotImplementedError(
            f"{self.item.value} {operation} is not implemented in the Phase 1 skeleton",
            stage=self.item.value,
        )

    def read_current_version(self, device: DeviceSession) -> Version:
        raise self._pending("version reading")

    def resolve_package(self, context: UpgradeContext) -> Package:
        raise self._pending("package resolution")

    def install(self, context: UpgradeContext, package: Package) -> InstallReport:
        raise self._pending("installation")
