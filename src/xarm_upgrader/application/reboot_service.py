"""Device reboot boundary; at most one whole-controller reboot per run."""

from __future__ import annotations

from xarm_upgrader.domain.exceptions import UpgradeNotImplementedError
from xarm_upgrader.domain.ports import DeviceSession


class RebootService:
    """Reboot once after all enabled modules succeed, then wait/reconnect."""

    def reboot_once_and_wait(self, session: DeviceSession, *, timeout_s: float) -> bool:
        """Return whether the controller came back within ``timeout_s``.

        Phase 2 must poll TCP 22, SSH, port 18333, and SDK connection as
        specified in docs/ARCHITECTURE.md. No reboot is issued here.
        """
        raise UpgradeNotImplementedError(
            "controller reboot and reconnect polling are not implemented in the Phase 1 skeleton",
            stage="reboot",
        )
