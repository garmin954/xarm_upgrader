"""设备适配层架构读取的单元测试。

只覆盖 ``uname -m`` 执行与 18330 单向交叉校验；纯解析/支持范围策略见
``test_architecture_policy.py``。
"""

from __future__ import annotations

import pytest

from xarm_upgrader.devices.xarm_controller.architecture import read_architecture
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.exceptions import ArchitectureMismatchError, DeviceReadError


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
