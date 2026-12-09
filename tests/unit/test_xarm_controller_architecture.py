"""架构读取与交叉校验的单元测试。

不连接设备、不执行 ``uname``。
"""

from __future__ import annotations

import pytest

from xarm_upgrader.devices.xarm_controller.architecture import (
    UNAME_TO_ARCHITECTURE,
    ensure_supported_architecture,
    parse_uname_machine,
    read_architecture,
)
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.exceptions import ArchitectureMismatchError, DeviceReadError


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


def test_read_architecture_runs_uname() -> None:
    calls: list[str] = []

    def run(command: str) -> str:
        calls.append(command)
        return "aarch64\n"

    assert read_architecture(run) is Architecture.AARCH64
    assert calls == ["uname -m"]


def test_read_architecture_rejects_x86_by_default() -> None:
    """读得到 x86_64 是合法结果；是否支持由 ``ensure_supported_architecture`` 决定。"""
    assert read_architecture(lambda _command: "x86_64") is Architecture.X86_64


def test_18330_responding_with_x86_is_a_contradiction() -> None:
    """新固件服务只在 ARM 控制器上运行；与 x86_64 冲突必须阻断。"""
    with pytest.raises(ArchitectureMismatchError) as caught:
        read_architecture(
            lambda _command: "x86_64",
            new_firmware_probe=lambda: True,
        )
    assert "disagree" in str(caught.value)


def test_18330_silent_with_aarch64_is_fine() -> None:
    """老固件 ARM 控制器没有 18330 服务；无响应不能反推为 x86。"""
    assert (
        read_architecture(lambda _command: "aarch64", new_firmware_probe=lambda: False)
        is Architecture.AARCH64
    )


def test_18330_responding_with_aarch64_is_fine() -> None:
    assert (
        read_architecture(lambda _command: "aarch64", new_firmware_probe=lambda: True)
        is Architecture.AARCH64
    )


def test_probe_is_not_called_when_uname_fails() -> None:
    """``uname`` 报错时不应再探测 18330。"""
    called = {"probe": False}

    def probe() -> bool:
        called["probe"] = True
        return True

    with pytest.raises(DeviceReadError):
        read_architecture(lambda _command: "unknown-machine", new_firmware_probe=probe)
    assert called["probe"] is False


def test_ensure_supported_architecture_accepts_aarch64() -> None:
    assert ensure_supported_architecture(Architecture.AARCH64) is Architecture.AARCH64


def test_ensure_supported_architecture_rejects_x86() -> None:
    """初版不实现 x86 路径；必须显式阻断而不是安静继续。"""
    with pytest.raises(ArchitectureMismatchError) as caught:
        ensure_supported_architecture(Architecture.X86_64)
    assert "not implemented" in str(caught.value)
