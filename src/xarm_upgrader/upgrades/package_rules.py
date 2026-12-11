"""Package filename parsing and unique-match rules.

Filenames are only candidate filters. They do not prove package contents;
later phases must additionally validate manifests or in-archive metadata.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import PackageResolutionError, ResourceValidationError
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.utils.paths import iter_regular_files

_ARCH = r"(x86_64|aarch64)"
_VERSION = r"(\d+\.\d+\.\d+)"
_FILENAME_PATTERNS: dict[UpgradeItemType, re.Pattern[str]] = {
    UpgradeItemType.FIRMWARE: re.compile(rf"^xarmcontroller-{_ARCH}-{_VERSION}\.tar\.gz$"),
    UpgradeItemType.STUDIO: re.compile(rf"^xarmstudio-{_ARCH}-{_VERSION}\.tar\.gz$"),
    UpgradeItemType.SERVO: re.compile(rf"^ServoGD32F4[^_]*_V{_VERSION}_.+\.bin$"),
    UpgradeItemType.END_IO: re.compile(rf"^xArmEndIOApp_V{_VERSION}_.+\.bin$"),
    UpgradeItemType.SAFE: re.compile(rf"^xArmSafeApp_V{_VERSION}_.+\.bin$"),
    UpgradeItemType.PWR: re.compile(rf"^xArmPwrApp_V{_VERSION}_.+\.bin$"),
}
_ARCH_BY_TOKEN = {
    Architecture.AARCH64.value: Architecture.AARCH64,
    Architecture.X86_64.value: Architecture.X86_64,
}
MODULE_PACKAGE_DIRS: dict[UpgradeItemType, Path] = {
    UpgradeItemType.FIRMWARE: Path("firmware"),
    UpgradeItemType.STUDIO: Path("studio"),
    UpgradeItemType.SERVO: Path("driver/servo"),
    UpgradeItemType.END_IO: Path("driver/end_io"),
    UpgradeItemType.SAFE: Path("driver/safe"),
    UpgradeItemType.PWR: Path("driver/power"),
}


@dataclass(frozen=True, slots=True)
class PackageFilename:
    """Data recoverable from a package filename alone."""

    item: UpgradeItemType
    version: Version
    architecture: Architecture | None


def parse_package_filename(item: UpgradeItemType, filename: str) -> PackageFilename | None:
    """Parse a package filename, returning ``None`` when it does not match."""
    match = _FILENAME_PATTERNS[item].fullmatch(Path(filename).name)
    if match is None:
        return None
    if item in (UpgradeItemType.FIRMWARE, UpgradeItemType.STUDIO):
        architecture = _ARCH_BY_TOKEN[match[1]]
        version = Version.parse(match[2])
    else:
        architecture = None
        version = Version.parse(match[1])
    return PackageFilename(item=item, version=version, architecture=architecture)


def matches_target(
    parsed: PackageFilename,
    target: Version,
    *,
    architecture: Architecture | None = None,
) -> bool:
    """Exact target match plus optional architecture match."""
    if not parsed.version.same_as(target):
        return False
    if architecture is not None and parsed.architecture is not None:
        return parsed.architecture is architecture
    return True


def package_directory(package_root: Path, item: UpgradeItemType) -> Path:
    """Return the documented module-level package directory."""
    return package_root / MODULE_PACKAGE_DIRS[item]


def find_unique_package(
    directory: Path,
    item: UpgradeItemType,
    target: Version,
    *,
    architecture: Architecture | None = None,
) -> Path:
    """Find exactly one readable package in ``directory``.

    Zero or multiple candidates raise ``PackageResolutionError``. The caller
    must not choose a "latest" package or rely on directory order.
    """
    if not directory.is_dir():
        raise ResourceValidationError(
            f"package directory does not exist: {directory}",
            stage="packages",
        )
    try:
        entries = sorted(directory.iterdir(), key=lambda path: path.name)
    except OSError as exc:
        raise ResourceValidationError(
            f"cannot list package directory {directory}: {exc}",
            stage="packages",
            cause=exc,
        ) from exc
    candidates: list[Path] = []
    for path in entries:
        if path.is_symlink() or not path.is_file():
            continue
        parsed = parse_package_filename(item, path.name)
        if parsed is None or not matches_target(parsed, target, architecture=architecture):
            continue
        validate_readable_package(path)
        candidates.append(path)
    if not candidates:
        raise PackageResolutionError(
            f"no package matches {item.value} version {target.normalized} in {directory}",
            stage="packages",
        )
    if len(candidates) > 1:
        names = ", ".join(path.name for path in candidates)
        raise PackageResolutionError(
            f"multiple packages match {item.value} version {target.normalized}: {names}; "
            "remove the ambiguity manually",
            stage="packages",
        )
    return candidates[0]


def iter_package_candidates(
    directory: Path,
    item: UpgradeItemType,
    target: Version,
    *,
    architecture: Architecture | None = None,
) -> tuple[Path, ...]:
    """Return all matching readable package files below ``directory``.

    Used by ``--check`` before the device model is known. An empty tuple is
    allowed here; the caller decides whether that is an error.
    """
    if not directory.is_dir():
        raise ResourceValidationError(
            f"package directory does not exist: {directory}",
            stage="packages",
        )
    candidates: list[Path] = []
    for path in iter_regular_files(directory):
        parsed = parse_package_filename(item, path.name)
        if parsed is None or not matches_target(parsed, target, architecture=architecture):
            continue
        validate_readable_package(path)
        candidates.append(path)
    return tuple(sorted(candidates, key=lambda path: path.as_posix()))


def validate_readable_package(path: Path) -> None:
    """确认包是非空、可读的普通文件。"""
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ResourceValidationError(
            f"cannot inspect package {path}: {exc}",
            stage="packages",
            cause=exc,
        ) from exc
    if size <= 0:
        raise ResourceValidationError(
            f"package is empty: {path}",
            stage="packages",
        )
    if not os.access(path, os.R_OK):
        raise ResourceValidationError(
            f"package is not readable: {path}",
            stage="packages",
        )


def sha256_of(path: Path) -> str:
    """流式计算文件 SHA256；所有包类型共用这一份实现。"""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise PackageResolutionError(
            f"cannot hash package {path}: {exc}",
            stage="packages",
            cause=exc,
        ) from exc
    return digest.hexdigest()
