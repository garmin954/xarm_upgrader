"""Per-device orchestration boundary."""

from __future__ import annotations

from xarm_upgrader.application.device_upgrade_runner import DeviceUpgradeRunner
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.application.reboot_service import RebootService
from xarm_upgrader.application.result_service import ResultService
from xarm_upgrader.application.verification_service import VerificationService
from xarm_upgrader.domain.exceptions import UpgradeNotImplementedError
from xarm_upgrader.domain.models.results import DeviceUpgradeResult
from xarm_upgrader.domain.ports import DeviceSession


class UpgradeOrchestrator:
    """Coordinates one device through preflight, modules, reboot, and verify."""

    def __init__(
        self,
        *,
        preflight: PreflightService,
        runner: DeviceUpgradeRunner,
        reboot: RebootService,
        verification: VerificationService,
        results: ResultService,
    ) -> None:
        self._preflight = preflight
        self._runner = runner
        self._reboot = reboot
        self._verification = verification
        self._results = results

    def upgrade_device(
        self,
        session: DeviceSession,
        request: BatchRequest,
    ) -> DeviceUpgradeResult:
        """Run the documented single-device flow.

        The Phase 1 skeleton stops before any identity or version read, so no
        write operation can occur.
        """
        raise UpgradeNotImplementedError(
            "single-device orchestration is not implemented in the Phase 1 skeleton",
            stage="orchestration",
        )
