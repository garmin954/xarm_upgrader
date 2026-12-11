"""Resolved upgrade package metadata."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.version import Version


@dataclass(frozen=True, slots=True)
class PackageInspection:
    """包内容校验结果。

    由计划阶段的统一包校验 module 生成，随 ``Package`` 传给安装阶段，避免
    安装器再次扫描同一个归档。字段按包类型使用：固件填
    ``controller_member`` / ``member_count``，Studio 填 ``key_file_sizes``。
    """

    declared_version: Version
    key_file_sizes: tuple[tuple[str, int], ...] = ()
    controller_member: str | None = None
    member_count: int | None = None


@dataclass(frozen=True, slots=True)
class Package:
    """A package that satisfied exact version, model, and architecture checks."""

    item: UpgradeItemType
    version: Version
    path: Path
    sha256: str | None = None
    size_bytes: int | None = None
    #: 计划阶段的内容校验结果；直接构造 ``Package`` 的调用方可以为空。
    inspection: PackageInspection | None = None
