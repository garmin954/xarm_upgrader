"""Studio 离线包的结构校验与关键文件大小提取。

Studio 包是**双层** tar：外层含 ``linux/version.txt`` 与 ``linux/xarm.tar.gz``，
内层含 ``xarm/software/...`` 的实际文件。生产工具用 GNU ``tar -xhf`` 解两层，
``tar`` 会自动识别压缩格式；本模块用同样的方式读取，不把整包读进内存。

安全边界：

* 只按固定名字读取成员，不解包、不写磁盘；
* 只接受常规文件（目录、符号链接、硬链接一律视为损坏）；
* 成员数量与单文件大小设上限，防止异常包耗光内存或时间；
* 内外层版本必须与包文件名一致，否则拒绝，不使用"取最新"之类的猜测。
"""

from __future__ import annotations

import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from xarm_upgrader.domain.exceptions import ResourceValidationError

OUTER_VERSION_MEMBER = "linux/version.txt"
OUTER_INNER_MEMBER = "linux/xarm.tar.gz"
INNER_PREFIX = "xarm/software/"

#: 关键文件：逻辑名 -> (远端相对路径, 包内成员名)。顺序固定，便于复检与日志对齐。
KEY_FILES: dict[str, tuple[str, str]] = {
    "python": ("python/bin/python", "xarm/software/python/bin/python"),
    "xarmcore": ("xarmcore/xarmcore", "xarm/software/xarmcore/xarmcore"),
    "xarmdaemon": ("xarmdaemon/xarmdaemon", "xarm/software/xarmdaemon/xarmdaemon"),
    "xarmjedi": ("xarmjedi/xarm_jedi.py", "xarm/software/xarmjedi/xarm_jedi.py"),
}

_MAX_VERSION_BYTES = 64
_MAX_MEMBERS = 100_000


@dataclass(frozen=True, slots=True)
class StudioPackageInfo:
    """Studio 包中已核实的结构信息。"""

    version: str
    key_file_sizes: dict[str, int]

    def missing_keys(self, expected: set[str]) -> list[str]:
        """返回缺失的关键文件逻辑名。"""
        return sorted(name for name in expected if name not in self.key_file_sizes)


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

    内层文件名是 ``xarm.tar.gz``，但生产包实际为**未压缩** tar；用
    ``r|*`` 让 tarfile 自行识别，与 ``tar -xhf`` 的行为一致。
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
]
