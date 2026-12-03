"""Version comparison decisions."""

from __future__ import annotations

from enum import Enum


class VersionDecision(str, Enum):
    """Outcome of comparing a current version with the configured target."""

    SKIP = "SKIP"
    INSTALL = "INSTALL"
    BLOCK = "BLOCK"
