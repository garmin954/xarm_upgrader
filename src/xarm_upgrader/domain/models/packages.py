"""Resolved upgrade package metadata."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.version import Version


@dataclass(frozen=True, slots=True)
class Package:
    """A package that satisfied exact version, model, and architecture checks."""

    item: UpgradeItemType
    version: Version
    path: Path
    sha256: str | None = None
    size_bytes: int | None = None
