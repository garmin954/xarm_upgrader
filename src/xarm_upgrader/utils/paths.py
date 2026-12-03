"""Path-containment and safe file iteration helpers."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

from xarm_upgrader.domain.exceptions import ResourceValidationError


def resolve_within(base: Path, value: str | Path) -> Path:
    """Resolve ``value`` under ``base`` and reject traversal or escape.

    Absolute paths inside ``base`` are accepted. Any path resolving outside
    ``base`` (including via symlinks) raises ``ResourceValidationError``.
    """
    base_resolved = base.resolve(strict=False)
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = base_resolved / candidate
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise ResourceValidationError(
            f"cannot resolve path {candidate}: {exc}",
            stage="paths",
            cause=exc,
        ) from exc
    try:
        common = os.path.commonpath(
            [os.path.normcase(str(base_resolved)), os.path.normcase(str(resolved))]
        )
    except ValueError as exc:
        raise ResourceValidationError(
            f"path escapes project root: {value}",
            stage="paths",
            cause=exc,
        ) from exc
    if common != os.path.normcase(str(base_resolved)):
        raise ResourceValidationError(
            f"path escapes project root: {value}",
            stage="paths",
        )
    return resolved


def resolve_input_path(base: Path, value: str | Path) -> Path:
    """Resolve a user-supplied input path, allowing absolute locations."""
    candidate = Path(value)
    if candidate.is_absolute():
        return candidate.resolve(strict=False)
    return (base / candidate).resolve(strict=False)


def _raise_walk_error(error: OSError) -> None:
    raise ResourceValidationError(
        f"cannot read directory while scanning resources: {error}",
        stage="resources",
        cause=error,
    )


def iter_regular_files(root: Path) -> Iterator[Path]:
    """Yield regular, non-symlink files below ``root`` without following links."""
    for directory, _dirnames, filenames in os.walk(
        root, onerror=_raise_walk_error, followlinks=False
    ):
        directory_path = Path(directory)
        for filename in filenames:
            path = directory_path / filename
            try:
                if path.is_symlink() or not path.is_file():
                    continue
            except OSError as exc:
                raise ResourceValidationError(
                    f"cannot inspect file {path}: {exc}",
                    stage="resources",
                    cause=exc,
                ) from exc
            yield path
