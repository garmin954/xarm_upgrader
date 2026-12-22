"""Studio 离线包的结构校验与关键文件大小提取。

Studio 包是双层 tar：外层含 ``linux/version.txt`` 与 ``linux/xarm.tar.gz``，
内层含 ``xarm/software/...`` 的实际文件；用 ``tar`` 同样的方式流式读取。
安全边界：只按固定名字读取，不解包、不写盘；只接受常规文件；成员数与
单文件大小设上限；内外层版本必须与包文件名一致，不做“取最新”猜测。
"""

from __future__ import annotations

import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from xarm_upgrader.domain.exceptions import ResourceValidationError
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.studio.layout import INNER_PREFIX, KEY_FILES

OUTER_VERSION_MEMBER = "linux/version.txt"
OUTER_INNER_MEMBER = "linux/xarm.tar.gz"

_MAX_VERSION_BYTES = 64
_MAX_MEMBERS = 100_000


@dataclass(frozen=True, slots=True)
class StudioPackageInfo:
    """Studio 包中已核实的结构信息。"""

    version: str
    key_file_sizes: dict[str, int]


def read_package_info(package_path: Path) -> StudioPackageInfo:
    """读取并校验 Studio 包结构。

    失败一律抛 ``ResourceValidationError``：包损坏时不得继续上传或安装。
    """
    path = Path(package_path)
    if not path.is_file():
        raise ResourceValidationError(f"studio package does not exist: {path}", stage="archive")
    try:
        with tarfile.open(path, "r:*") as outer:
            version = _read_version(outer, path)
            inner_file = _open_regular_member(outer, OUTER_INNER_MEMBER, path)
            if inner_file is None:
                raise ResourceValidationError(
                    f"studio package is missing {OUTER_INNER_MEMBER}: {path}",
                    stage="archive",
                )
            sizes = _read_key_file_sizes(inner_file, path)
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ResourceValidationError(
            f"cannot read studio package {path}: {exc}",
            stage="archive",
            cause=exc,
        ) from exc
    missing = sorted(set(KEY_FILES) - set(sizes))
    if missing:
        raise ResourceValidationError(
            f"studio package is missing key files {missing}: {path}",
            stage="archive",
        )
    return StudioPackageInfo(version=version, key_file_sizes=sizes)


def validate_package_version(
    info: StudioPackageInfo,
    expected: Version,
    path: Path,
) -> Version:
    """解析并校验包内自述版本；版本一致性只在这里定义一份。"""
    declared = Version.try_parse(info.version)
    if not declared.is_parseable:
        raise ResourceValidationError(
            f"studio package {path} declares an unparseable version {info.version!r}",
            stage="studio_package",
        )
    if not declared.same_as(expected):
        raise ResourceValidationError(
            f"studio package {path} declares version {declared.normalized} "
            f"but the configured target is {expected.normalized}",
            stage="studio_package",
        )
    return declared


def _read_version(outer: tarfile.TarFile, path: Path) -> str:
    """读取外层 ``linux/version.txt``。"""
    handle = _open_regular_member(outer, OUTER_VERSION_MEMBER, path)
    if handle is None:
        raise ResourceValidationError(
            f"studio package is missing {OUTER_VERSION_MEMBER}: {path}",
            stage="archive",
        )
    with handle:
        raw = handle.read(_MAX_VERSION_BYTES + 1)
    if len(raw) > _MAX_VERSION_BYTES:
        raise ResourceValidationError(
            f"{OUTER_VERSION_MEMBER} is unexpectedly large in {path}",
            stage="archive",
        )
    try:
        text = raw.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise ResourceValidationError(
            f"{OUTER_VERSION_MEMBER} is not valid UTF-8 in {path}",
            stage="archive",
            cause=exc,
        ) from exc
    if not text:
        raise ResourceValidationError(
            f"{OUTER_VERSION_MEMBER} is empty in {path}",
            stage="archive",
        )
    return text


def _read_key_file_sizes(inner: IO[bytes], path: Path) -> dict[str, int]:
    """流式扫描内层 tar，只记录关键文件的大小。

    内层名虽为 ``xarm.tar.gz``，实际可能为未压缩 tar；用 ``r|*`` 让 tarfile
    自行识别，与 ``tar -xhf`` 的行为一致。
    """
    wanted = {member: name for name, (_, member) in KEY_FILES.items()}
    sizes: dict[str, int] = {}
    try:
        with tarfile.open(fileobj=inner, mode="r|*") as inner_tar:
            for count, member in enumerate(inner_tar, start=1):
                if count > _MAX_MEMBERS:
                    raise ResourceValidationError(
                        f"inner tar of {path} has more than {_MAX_MEMBERS} members",
                        stage="archive",
                    )
                name = wanted.get(member.name)
                if name is None:
                    continue
                if not member.isreg():
                    raise ResourceValidationError(
                        f"key file is not a regular file: {member.name} in {path}",
                        stage="archive",
                    )
                if member.size <= 0:
                    raise ResourceValidationError(
                        f"key file is empty: {member.name} in {path}",
                        stage="archive",
                    )
                sizes[name] = member.size
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ResourceValidationError(
            f"cannot read inner tar of {path}: {exc}",
            stage="archive",
            cause=exc,
        ) from exc
    return sizes


def _open_regular_member(
    archive: tarfile.TarFile,
    member_name: str,
    path: Path,
) -> IO[bytes] | None:
    """按名字取常规文件句柄；不存在返回 ``None``，类型不符直接报错。"""
    try:
        member = archive.getmember(member_name)
    except KeyError:
        return None
    if not member.isreg():
        raise ResourceValidationError(
            f"{member_name} is not a regular file in {path}",
            stage="archive",
        )
    handle = archive.extractfile(member)
    if handle is None:
        raise ResourceValidationError(
            f"cannot open {member_name} in {path}",
            stage="archive",
        )
    return handle


__all__ = [
    "INNER_PREFIX",
    "KEY_FILES",
    "OUTER_INNER_MEMBER",
    "OUTER_VERSION_MEMBER",
    "StudioPackageInfo",
    "read_package_info",
    "validate_package_version",
]
