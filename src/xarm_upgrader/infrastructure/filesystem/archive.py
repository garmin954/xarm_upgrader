"""Safe tar inspection/extraction and directory replacement helpers.

The installer does not call these helpers yet, but they establish the security
invariants required by docs/CONFIGURATION.md §6: validate members first, extract
only into a fresh temporary directory, and let the caller swap directories only
after verification.
"""

from __future__ import annotations

import os
import re
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from xarm_upgrader.domain.exceptions import ResourceValidationError
from xarm_upgrader.utils.paths import resolve_within

_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


def _validated_relative_name(member: tarfile.TarInfo) -> PurePosixPath:
    name = member.name
    if not name or "\x00" in name:
        raise ResourceValidationError("tar member has an empty or invalid name", stage="archive")
    if "\\" in name:
        raise ResourceValidationError(
            f"tar member uses a backslash path separator: {name!r}",
            stage="archive",
        )
    if _WINDOWS_DRIVE.match(name):
        raise ResourceValidationError(
            f"tar member has a Windows drive prefix: {name!r}",
            stage="archive",
        )
    path = PurePosixPath(name)
    if path.is_absolute():
        raise ResourceValidationError(
            f"tar member has an absolute path: {name!r}",
            stage="archive",
        )
    if not path.parts or any(part in ("", ".", "..") for part in path.parts):
        raise ResourceValidationError(
            f"tar member contains a traversal or empty component: {name!r}",
            stage="archive",
        )
    if member.issym() or member.islnk():
        raise ResourceValidationError(
            f"tar member is a link, which is not allowed: {name!r}",
            stage="archive",
        )
    if not (member.isreg() or member.isdir()):
        raise ResourceValidationError(
            f"tar member is not a regular file or directory: {name!r}",
            stage="archive",
        )
    return path


def extract_tar_to_temp(archive: Path, parent_dir: Path) -> Path:
    """Validate ``archive`` and extract it into a fresh directory under ``parent_dir``.

    Returns the temporary directory. The caller owns it and must remove or
    atomically move it. No archive member may write outside that directory.
    """
    try:
        parent_dir.mkdir(parents=True, exist_ok=True)
        temp_dir = Path(tempfile.mkdtemp(prefix=".xarm-extract-", dir=parent_dir))
    except OSError as exc:
        raise ResourceValidationError(
            f"cannot create extraction directory under {parent_dir}: {exc}",
            stage="archive",
            cause=exc,
        ) from exc

    try:
        with tarfile.open(archive, mode="r:*") as tar:
            members = tar.getmembers()
            validated: list[tuple[tarfile.TarInfo, PurePosixPath]] = []
            seen_files: set[str] = set()
            for member in members:
                if member.name in (".", "./") and member.isdir():
                    continue
                relative = _validated_relative_name(member)
                target = resolve_within(temp_dir, str(relative))
                if member.isreg():
                    key = os.path.normcase(target.as_posix())
                    if key in seen_files:
                        raise ResourceValidationError(
                            f"tar contains duplicate file entries: {member.name!r}",
                            stage="archive",
                        )
                    seen_files.add(key)
                validated.append((member, relative))
            for member, relative in validated:
                target = resolve_within(temp_dir, str(relative))
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                if source is None:
                    raise ResourceValidationError(
                        f"cannot read tar member: {member.name!r}",
                        stage="archive",
                    )
                with source, target.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
                try:
                    target.chmod(member.mode & 0o777)
                except OSError as exc:
                    raise ResourceValidationError(
                        f"cannot set permissions on extracted file {target}: {exc}",
                        stage="archive",
                        cause=exc,
                    ) from exc
    except ResourceValidationError:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    except (tarfile.TarError, OSError, EOFError) as exc:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise ResourceValidationError(
            f"cannot extract archive {archive}: {exc}",
            stage="archive",
            cause=exc,
        ) from exc
    return temp_dir


def replace_directory(source: Path, destination: Path) -> Path | None:
    """Move ``source`` to ``destination``, retaining the old tree as a backup.

    Returns the backup path when a previous destination existed. The caller
    must delete that backup only after post-upgrade verification succeeds.
    """
    if not source.is_dir():
        raise ResourceValidationError(
            f"replacement source is not a directory: {source}",
            stage="archive",
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    backup: Path | None = None
    if destination.is_symlink() or destination.exists():
        try:
            backup = Path(
                tempfile.mkdtemp(prefix=f".{destination.name}.backup-", dir=destination.parent)
            )
            backup.rmdir()
            os.replace(destination, backup)
        except OSError as exc:
            raise ResourceValidationError(
                f"cannot move existing directory aside: {destination}: {exc}",
                stage="archive",
                cause=exc,
            ) from exc
    try:
        os.replace(source, destination)
    except OSError as exc:
        rollback_error: OSError | None = None
        if backup is not None and not destination.exists():
            try:
                os.replace(backup, destination)
            except OSError as rollback_exc:
                rollback_error = rollback_exc
        message = f"cannot replace directory {destination}: {exc}"
        if rollback_error is not None:
            message = f"{message}; restoring the backup also failed: {rollback_error}"
        raise ResourceValidationError(
            message,
            stage="archive",
            cause=exc,
        ) from exc
    return backup
