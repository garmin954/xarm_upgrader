"""Version comparison rules from docs/MODULES.md §3 and docs/UPGRADE_FLOW.md."""

from __future__ import annotations

from dataclasses import dataclass

from xarm_upgrader.domain.enums.version import VersionDecision
from xarm_upgrader.domain.models.version import Version


@dataclass(frozen=True, slots=True)
class VersionAssessment:
    """Decision and readable rationale for one current/target pair."""

    decision: VersionDecision
    reason: str


def assess_version(current: Version | None, target: Version) -> VersionAssessment:
    """Decide whether to skip, install, or block a module.

    Rules:
    - equal parsed versions -> SKIP (normal, not a failure);
    - different major -> BLOCK (no cross-major upgrade or downgrade);
    - same major, different version -> INSTALL (upgrade or downgrade);
    - unreadable or missing current version -> BLOCK.
    """
    if not target.is_parseable:
        return VersionAssessment(
            VersionDecision.BLOCK,
            f"target version {target.raw!r} is not parseable",
        )
    if current is None:
        return VersionAssessment(
            VersionDecision.BLOCK,
            "current version is unavailable",
        )
    if not current.is_parseable:
        raw = current.raw or "<empty>"
        return VersionAssessment(
            VersionDecision.BLOCK,
            f"current version {raw!r} is not parseable",
        )
    current_triple = current.require_triple()
    target_triple = target.require_triple()
    if current_triple[0] != target_triple[0]:
        return VersionAssessment(
            VersionDecision.BLOCK,
            (
                "cross-major version change is forbidden: "
                f"{current.normalized} -> {target.normalized}"
            ),
        )
    if current_triple == target_triple:
        return VersionAssessment(
            VersionDecision.SKIP,
            f"already at target version {target.normalized}",
        )
    return VersionAssessment(
        VersionDecision.INSTALL,
        f"install {current.normalized} -> {target.normalized}",
    )
