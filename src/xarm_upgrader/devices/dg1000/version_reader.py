"""DG1000 version reader placeholder.

The live mapping is intentionally absent until real sample values are captured
(docs/TASKS.md Phase 0). The adapter must convert SDK tuples/lists into
``DeviceVersions`` and must not leak raw structures into the application.
"""

from __future__ import annotations

from xarm_upgrader.domain.exceptions import UpgradeNotImplementedError
from xarm_upgrader.domain.models.device import DeviceVersions
from xarm_upgrader.domain.ports import DeviceSession


class Dg1000VersionReader:
    """Reads firmware, Studio, servo, end IO, safe, and PWR versions."""

    def read(self, session: DeviceSession) -> DeviceVersions:
        raise UpgradeNotImplementedError(
            "DG1000 version reading is not implemented in the Phase 1 skeleton",
            stage="versions",
        )
