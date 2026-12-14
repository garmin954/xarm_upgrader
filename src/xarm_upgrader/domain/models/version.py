"""保留设备原始字符串的版本值对象。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from xarm_upgrader.domain.exceptions import VersionParseError

_VERSION_PATTERN = re.compile(r"(\d+)\.(\d+)\.(\d+)")
_ABSENT_VERSION = "*.*.*"


@dataclass(frozen=True, slots=True)
class Version:
    """语义版本及产生它的原始文本。

    原始值不是纯 ``major.minor.patch`` 时 ``triple`` 为 ``None``；此类版本
    必须阻断升级，绝不能视为兼容。``raw`` 始终保留，报告可精确呈现设备返回值。
    """

    raw: str
    triple: tuple[int, int, int] | None = None

    @classmethod
    def try_parse(cls, raw: str) -> Version:
        """解析但不抛异常；无法解析时保留 ``triple=None``。"""
        match = _VERSION_PATTERN.fullmatch(raw.strip())
        if match is None:
            return cls(raw=raw)
        return cls(raw=raw, triple=(int(match[1]), int(match[2]), int(match[3])))

    @classmethod
    def parse(cls, raw: str) -> Version:
        """严格解析；格式错误时抛 ``VersionParseError``。"""
        version = cls.try_parse(raw)
        if version.triple is None:
            raise VersionParseError(f"cannot parse version: {raw!r}")
        return version

    @classmethod
    def absent(cls) -> Version:
        """返回 SDK 用于缺失板卡的哨兵版本。"""
        return cls(raw=_ABSENT_VERSION)

    @property
    def is_parseable(self) -> bool:
        return self.triple is not None

    @property
    def major(self) -> int | None:
        return None if self.triple is None else self.triple[0]

    @property
    def minor(self) -> int | None:
        return None if self.triple is None else self.triple[1]

    @property
    def patch(self) -> int | None:
        return None if self.triple is None else self.triple[2]

    @property
    def normalized(self) -> str:
        """返回 ``major.minor.patch``，无法解析时返回原始值。"""
        if self.triple is None:
            return self.raw
        return ".".join(str(part) for part in self.triple)

    def require_triple(self) -> tuple[int, int, int]:
        """返回解析后的三元组，否则抛出带类型的解析错误。"""
        if self.triple is None:
            raise VersionParseError(f"cannot parse version: {self.raw!r}")
        return self.triple

    def same_as(self, other: Version) -> bool:
        """比较解析后的数值；任一方无效时返回 ``False``。"""
        return self.triple is not None and self.triple == other.triple

    def __str__(self) -> str:
        return self.raw
