"""Controller-side flash tool wrapper.

The verified invocation contract is documented in ``docs/DRIVER_FLASH.md`` §0
and the initial-release behavior baseline in §9.1: follow the production
tool's logic, including its lack of automatic recovery.

Per-board sequence (must match the production tool):

1. Upload ``arm_tool.tar.gz`` and extract it to
   ``/home/uf/joint_lite6_flash_tool``.
2. Upload the package BIN under its fixed remote name.
3. Run ``sudo python3 /home/uf/joint_lite6_flash_tool/flash.py {axis} {s_id}
   {0} {600} {io_version}`` exactly once.
4. Treat success only as ``ALL_SUCCEED_FLAG:T`` in stdout/stderr **and** a
   zero process exit code; re-read versions after the controller reboot.

Failure policy (production parity): stop the current device, do not retry,
do not restore ``amba-pl011``, do not restart killed services, and do not
reboot. Recovery is left to the operator and the platform procedure, if any.
"""

from __future__ import annotations

from xarm_upgrader.domain.exceptions import UpgradeNotImplementedError
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, UpgradeContext


class ControllerFlashTool:
    """Runs the controller-side flash tool for one board."""

    def install(self, context: UpgradeContext, package: Package) -> InstallReport:
        raise UpgradeNotImplementedError(
            "driver flashing is not implemented in the Phase 1 skeleton; "
            "port the verified flash.py contract in Phase 1.5/4",
            stage="drivers",
        )
