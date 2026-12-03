"""Package filename parsing and unique-match tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import (
    PackageResolutionError,
    ResourceValidationError,
)
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.package_rules import (
    find_unique_package,
    iter_package_candidates,
    package_directory,
    parse_package_filename,
)


@pytest.mark.parametrize(
    ("item", "filename", "version", "architecture"),
    [
        (
            UpgradeItemType.FIRMWARE,
            "xarmcontroller-aarch64-2.8.2.tar.gz",
            "2.8.2",
            Architecture.AARCH64,
        ),
        (
            UpgradeItemType.STUDIO,
            "xarmstudio-x86_64-2.8.2.tar.gz",
            "2.8.2",
            Architecture.X86_64,
        ),
        (
            UpgradeItemType.SERVO,
            "ServoGD32F425App_V5.0.19_debug_20261103.bin",
            "5.0.19",
            None,
        ),
        (
            UpgradeItemType.END_IO,
            "xArmEndIOApp_V3.1.7_debug_20260811.bin",
            "3.1.7",
            None,
        ),
        (
            UpgradeItemType.SAFE,
            "xArmSafeApp_V5.6.15_debug_20260506.bin",
            "5.6.15",
            None,
        ),
        (
            UpgradeItemType.PWR,
            "xArmPwrApp_V5.6.11_debug_20250703.bin",
            "5.6.11",
            None,
        ),
    ],
)
def test_parse_package_filenames(
    item: UpgradeItemType,
    filename: str,
    version: str,
    architecture: Architecture | None,
) -> None:
    parsed = parse_package_filename(item, filename)
    assert parsed is not None
    assert parsed.version.raw == version
    assert parsed.architecture is architecture


def test_non_matching_names_return_none() -> None:
    assert parse_package_filename(UpgradeItemType.FIRMWARE, "firmware.bin") is None
    assert parse_package_filename(UpgradeItemType.SERVO, "xArmSafeApp_V5.6.15_x.bin") is None


def test_find_unique_package(tmp_path: Path) -> None:
    directory = tmp_path / "servo"
    directory.mkdir()
    package = directory / "ServoGD32F425App_V5.0.19_debug_20261103.bin"
    package.write_bytes(b"x")
    target = Version.parse("5.0.19")
    assert find_unique_package(directory, UpgradeItemType.SERVO, target) == package


def test_no_candidate_raises(tmp_path: Path) -> None:
    target = Version.parse("5.0.19")
    with pytest.raises(PackageResolutionError):
        find_unique_package(tmp_path, UpgradeItemType.SERVO, target)


def test_multiple_candidates_require_manual_resolution(tmp_path: Path) -> None:
    directory = tmp_path / "servo"
    directory.mkdir()
    first = directory / "ServoGD32F425App_V5.0.19_debug_a.bin"
    second = directory / "ServoGD32F425App_V5.0.19_debug_b.bin"
    first.write_bytes(b"x")
    second.write_bytes(b"y")
    target = Version.parse("5.0.19")
    with pytest.raises(PackageResolutionError) as caught:
        find_unique_package(directory, UpgradeItemType.SERVO, target)
    assert "multiple" in str(caught.value)


def test_wrong_target_or_architecture_is_no_candidate(tmp_path: Path) -> None:
    directory = tmp_path / "firmware"
    directory.mkdir()
    x86 = directory / "xarmcontroller-x86_64-2.8.2.tar.gz"
    x86.write_bytes(b"x")
    with pytest.raises(PackageResolutionError):
        find_unique_package(
            directory,
            UpgradeItemType.FIRMWARE,
            Version.parse("2.8.2"),
            architecture=Architecture.AARCH64,
        )
    with pytest.raises(PackageResolutionError):
        find_unique_package(
            directory,
            UpgradeItemType.FIRMWARE,
            Version.parse("2.8.3"),
            architecture=Architecture.X86_64,
        )


def test_empty_package_is_a_resource_error(tmp_path: Path) -> None:
    directory = tmp_path / "servo"
    directory.mkdir()
    package = directory / "ServoGD32F425App_V5.0.19_debug.bin"
    package.write_bytes(b"")
    with pytest.raises(ResourceValidationError):
        find_unique_package(directory, UpgradeItemType.SERVO, Version.parse("5.0.19"))


def test_recursive_candidates_find_real_end_io_layout(tmp_path: Path) -> None:
    nested = tmp_path / "driver" / "end_io" / "xarm1350"
    nested.mkdir(parents=True)
    package = nested / "xArmEndIOApp_V3.1.7_debug_20260811.bin"
    package.write_bytes(b"x")
    candidates = iter_package_candidates(
        tmp_path / "driver" / "end_io",
        UpgradeItemType.END_IO,
        Version.parse("3.1.7"),
    )
    assert candidates == (package,)


def test_package_directory_layout() -> None:
    assert package_directory(Path("packages"), UpgradeItemType.SAFE) == Path("packages/driver/safe")
