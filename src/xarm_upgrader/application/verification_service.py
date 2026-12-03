"""Post-reboot version verification boundary."""

from __future__ import annotations

from xarm_upgrader.domain.exceptions import UpgradeNotImplementedError
from xarm_upgrader.domain.models.results import ModuleResult
from xarm_upgrader.domain.models.upgrade import UpgradePlan
from xarm_upgrader.domain.ports import DeviceSession


class VerificationService:
    """Re-read every enabled module version after reconnect."""

    def verify(
        self,
        session: DeviceSession,
        plan: UpgradePlan,
    ) -> tuple[ModuleResult, ...]:
        """Verify all enabled modules against target versions.

        A fresh connection and a fresh version read are mandatory; historical
        state from before the reboot is never reused.
        """
        raise UpgradeNotImplementedError(
            "post-reboot verification is not implemented in the Phase 1 skeleton",
            stage="verification",
        )
