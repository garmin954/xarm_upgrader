"""架构策略的纯规则测试（Domain，不执行 I/O）。"""

from __future__ import annotations

import pytest

from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.exceptions import ArchitectureMismatchError, DeviceReadError
from xarm_upgrader.domain.policies.architecture import (
    UNAME_TO_ARCHITECTURE,
    ensure_supported_architecture,
    parse_uname_machine,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("aarch64", Architecture.AARCH64),
        ("aarch64\n", Architecture.AARCH64),
        ("  aarch64  ", Architecture.AARCH64),
        ("AARCH64", Architecture.AARCH64),
        ("arm64", Architecture.AARCH64),
        ("x86_64", Architecture.X86_64),
        ("amd64", Architecture.X86_64),
    ],
)
def test_parse_known_machine_types(raw: str, expected: Architecture) -> None:
    assert parse_uname_machine(raw) is expected


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "armv7l", "i686", "mips", "aarch64-unknown-linux-gnu", "garbage"],
)
def test_unknown_machine_types_are_rejected(raw: str) -> None:
    """未知输出不得猜测；``armv7l`` 也不能当作 aarch64。"""
    with pytest.raises(DeviceReadError):
        parse_uname_machine(raw)


def test_every_known_value_maps_to_a_supported_architecture() -> None:
    """映射表不得引入枚举之外的值。"""
    for architecture in UNAME_TO_ARCHITECTURE.values():
        assert isinstance(architecture, Architecture)


def test_ensure_supported_architecture_accepts_aarch64() -> None:
    assert ensure_supported_architecture(Architecture.AARCH64) is Architecture.AARCH64


def test_ensure_supported_architecture_rejects_x86() -> None:
    """初版不实现 x86 路径；必须显式阻断而不是安静继续。"""
    with pytest.raises(ArchitectureMismatchError) as caught:
        ensure_supported_architecture(Architecture.X86_64)
    assert "not implemented" in str(caught.value)
