"""Version value object that preserves the raw string read from a device."""

from __future__ import annotations

import re
from dataclasses import dataclass

from xarm_upgrader.domain.exceptions import VersionParseError

_VERSION_PATTERN = re.compile(r"(\d+)\.(\d+)\.(\d+)")
_ABSENT_VERSION = "*.*.*"


@dataclass(frozen=True, slots=True)
class Version:
    """A semantic version plus the exact text it came from.

    ``triple`` is ``None`` when the raw value is not a plain
    ``major.minor.patch`` string. Such a version must block an upgrade; it
    must never be treated as compatible. ``raw`` is always preserved so
    reports show exactly what the device returned.
    """

    raw: str
    triple: tuple[int, int, int] | None = None

    @classmethod
    def try_parse(cls, raw: str) -> Version:
        """Parse without raising; unparseable input keeps ``triple=None``."""
        match = _VERSION_PATTERN.fullmatch(raw.strip())
        if match is None:
            return cls(raw=raw)
        return cls(raw=raw, triple=(int(match[1]), int(match[2]), int(match[3])))

    @classmethod
    def parse(cls, raw: str) -> Version:
        """Parse strictly, raising ``VersionParseError`` on malformed input."""
        version = cls.try_parse(raw)
        if version.triple is None:
            raise VersionParseError(f"cannot parse version: {raw!r}")
        return version

    @classmethod
    def absent(cls) -> Version:
        """Return the sentinel used by the SDK for a missing board."""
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
        """Return ``major.minor.patch`` or the untouched raw value."""
        if self.triple is None:
            return self.raw
        return ".".join(str(part) for part in self.triple)

    def require_triple(self) -> tuple[int, int, int]:
        """Return the parsed triple or raise a typed parse error."""
        if self.triple is None:
            raise VersionParseError(f"cannot parse version: {self.raw!r}")
        return self.triple

    def same_as(self, other: Version) -> bool:
        """Compare parsed numeric values; false when either side is invalid."""
        return self.triple is not None and self.triple == other.triple

    def __str__(self) -> str:
        return self.raw
