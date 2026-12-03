"""Studio module placeholder.

The Phase 3 port must fix every old-tool defect listed in docs/REUSE_MAP.md:
rollback comma, unchecked return values, size check, delayed backup cleanup,
and writing back ``release_config.json`` after offline install.
"""

from __future__ import annotations

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.upgrades.base import NotPortedUpgrader


class StudioUpgrader(NotPortedUpgrader):
    """Installs the xArm Studio offline package."""

    item = UpgradeItemType.STUDIO
