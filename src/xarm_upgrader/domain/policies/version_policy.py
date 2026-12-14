"""版本比较规则。"""

from __future__ import annotations

from dataclasses import dataclass

from xarm_upgrader.domain.enums.version import VersionDecision
from xarm_upgrader.domain.models.version import Version


@dataclass(frozen=True, slots=True)
class VersionAssessment:
    """一个当前/目标版本对的决策与可读理由。"""

    decision: VersionDecision
    reason: str


def assess_version(current: Version | None, target: Version) -> VersionAssessment:
    """决定跳过、安装还是阻断某个模块。

    规则：
    - 解析后版本相同 → SKIP（正常，不是失败）；
    - major 不同 → BLOCK（禁止跨 major 升级或降级）；
    - major 相同、版本不同 → INSTALL（允许升级或降级）；
    - 当前版本缺失或不可读 → BLOCK。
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
