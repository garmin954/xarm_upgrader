"""Version parsing and comparison policy tests."""

from __future__ import annotations

import pytest

from xarm_upgrader.domain.enums.version import VersionDecision
from xarm_upgrader.domain.exceptions import VersionParseError
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.policies.version_policy import assess_version


def test_parse_preserves_raw_and_normalizes() -> None:
    version = Version.parse("5.0.019")
    assert version.raw == "5.0.019"
    assert version.triple == (5, 0, 19)
    assert version.normalized == "5.0.19"
    assert (version.major, version.minor, version.patch) == (5, 0, 19)
    assert version.is_parseable


def test_try_parse_keeps_invalid_raw() -> None:
    version = Version.try_parse("v5.0.1")
    assert version.triple is None
    assert version.raw == "v5.0.1"
    assert version.normalized == "v5.0.1"
    assert not version.is_parseable


def test_strict_parse_rejects_invalid() -> None:
    with pytest.raises(VersionParseError) as caught:
        Version.parse("*.*.*")
    assert caught.value.code is not None


def test_absent_sentinel_is_not_parseable() -> None:
    absent = Version.absent()
    assert absent.raw == "*.*.*"
    assert not absent.is_parseable


def test_same_as_compares_numeric_triples() -> None:
    assert Version.parse("5.0.19").same_as(Version.parse("5.0.019"))
    assert not Version.try_parse("bad").same_as(Version.parse("0.0.0"))


def test_equal_versions_skip() -> None:
    assessment = assess_version(Version.parse("2.8.2"), Version.parse("2.8.2"))
    assert assessment.decision is VersionDecision.SKIP


def test_same_major_upgrade_installs() -> None:
    assessment = assess_version(Version.parse("2.7.9"), Version.parse("2.8.2"))
    assert assessment.decision is VersionDecision.INSTALL


def test_same_major_downgrade_installs() -> None:
    assessment = assess_version(Version.parse("2.9.0"), Version.parse("2.8.2"))
    assert assessment.decision is VersionDecision.INSTALL


def test_cross_major_blocks_in_both_directions() -> None:
    upgrade = assess_version(Version.parse("1.9.9"), Version.parse("2.8.2"))
    downgrade = assess_version(Version.parse("3.0.0"), Version.parse("2.8.2"))
    assert upgrade.decision is VersionDecision.BLOCK
    assert downgrade.decision is VersionDecision.BLOCK


def test_unparseable_or_missing_current_blocks() -> None:
    assert assess_version(None, Version.parse("2.8.2")).decision is VersionDecision.BLOCK
    assert (
        assess_version(Version.try_parse("*.*.*"), Version.parse("2.8.2")).decision
        is VersionDecision.BLOCK
    )


def test_unparseable_target_blocks() -> None:
    assert (
        assess_version(Version.parse("2.8.2"), Version.try_parse("latest")).decision
        is VersionDecision.BLOCK
    )
