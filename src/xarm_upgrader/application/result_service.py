"""Result construction shared by batch and device failures."""

from __future__ import annotations

from datetime import datetime, timezone

from xarm_upgrader.domain.enums.states import DeviceState
from xarm_upgrader.domain.exceptions import UpgradeCancelled, UpgradeError
from xarm_upgrader.domain.models.results import BatchResult, DeviceUpgradeResult


def utcnow() -> datetime:
    """Timezone-aware clock used consistently in reports."""
    return datetime.now(timezone.utc)


class ResultService:
    """Build immutable result objects without performing device I/O."""

    def failed_device(
        self,
        ip: str,
        error: UpgradeError,
        *,
        started_at: datetime | None = None,
    ) -> DeviceUpgradeResult:
        return DeviceUpgradeResult(
            ip=ip,
            state=DeviceState.FAILED,
            error_code=error.code,
            message=str(error),
            started_at=started_at or utcnow(),
            finished_at=utcnow(),
        )

    def stopped_device(
        self,
        ip: str,
        error: UpgradeError,
        *,
        started_at: datetime | None = None,
    ) -> DeviceUpgradeResult:
        return DeviceUpgradeResult(
            ip=ip,
            state=DeviceState.STOPPED,
            error_code=error.code,
            message=str(error),
            started_at=started_at or utcnow(),
            finished_at=utcnow(),
        )

    def blocked_device(
        self,
        ip: str,
        error: UpgradeError,
        *,
        started_at: datetime | None = None,
    ) -> DeviceUpgradeResult:
        return DeviceUpgradeResult(
            ip=ip,
            state=DeviceState.BLOCKED,
            error_code=error.code,
            message=str(error),
            started_at=started_at or utcnow(),
            finished_at=utcnow(),
        )

    def batch(
        self,
        devices: tuple[DeviceUpgradeResult, ...],
        *,
        started_at: datetime,
        finished_at: datetime,
        warnings: tuple[str, ...] = (),
    ) -> BatchResult:
        return BatchResult(
            devices=devices,
            started_at=started_at,
            finished_at=finished_at,
            warnings=warnings,
        )


def is_cancellation(error: UpgradeError) -> bool:
    """Typed check used to choose STOPPED instead of FAILED."""
    return isinstance(error, UpgradeCancelled)
