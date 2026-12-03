"""Serial batch boundary."""

from __future__ import annotations

from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.upgrade_orchestrator import UpgradeOrchestrator
from xarm_upgrader.devices.device_factory import DeviceFactory
from xarm_upgrader.domain.exceptions import UpgradeNotImplementedError
from xarm_upgrader.domain.models.results import BatchResult


class BatchManager:
    """Process IPs one at a time; never start a second device concurrently.

    Failure isolation contract (confirmed 2026-12-02): a failure on one device
    stops only that device. Its session is closed and the next IP is processed
    with a fresh session and a fresh identity/version read. An aggregate
    non-zero exit code does not change this execution rule. Operator
    cancellation is the only case that prevents later IPs from starting.
    """

    def __init__(self, factory: DeviceFactory, orchestrator: UpgradeOrchestrator) -> None:
        self._factory = factory
        self._orchestrator = orchestrator

    def run(self, request: BatchRequest) -> BatchResult:
        """Run the batch serially; implemented in Phase 2/5.

        The Phase 1 skeleton intentionally stops before opening a device
        session. Failure isolation and serial ordering are owned here.
        """
        raise UpgradeNotImplementedError(
            "batch execution is not implemented in the Phase 1 skeleton; "
            "no device connection was attempted",
            stage="batch",
        )
