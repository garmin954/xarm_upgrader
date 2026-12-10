"""架构识别与支持范围策略（纯规则，不做 I/O）。

``uname -m`` 的输出解析和“初版只实现 aarch64”的判断都属于领域策略；
设备适配层只负责执行命令并把输出交给这里。这样 Application 不需要为了
使用策略而 import ``devices``。
"""

from __future__ import annotations

from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.exceptions import ArchitectureMismatchError, DeviceReadError

#: ``uname -m`` 的已知取值 → 架构。别名覆盖不同发行版/内核的常见写法。
UNAME_TO_ARCHITECTURE: dict[str, Architecture] = {
    "aarch64": Architecture.AARCH64,
    "arm64": Architecture.AARCH64,
    "armv8l": Architecture.AARCH64,
    "x86_64": Architecture.X86_64,
    "amd64": Architecture.X86_64,
}


def parse_uname_machine(raw: str) -> Architecture:
    """把 ``uname -m`` 的输出转成 ``Architecture``。

    只接受精确的已知取值（大小写不敏感、去除首尾空白）。未知输出直接抛
    ``DeviceReadError``，不猜测、不默认。
    """
    value = raw.strip().lower()
    if not value:
        raise DeviceReadError("uname -m returned an empty string", stage="architecture")
    architecture = UNAME_TO_ARCHITECTURE.get(value)
    if architecture is None:
        known = ", ".join(sorted(UNAME_TO_ARCHITECTURE))
        raise DeviceReadError(
            f"uname -m returned unsupported machine type {raw.strip()!r}; known: {known}",
            stage="architecture",
        )
    return architecture


def ensure_supported_architecture(architecture: Architecture) -> Architecture:
    """初版只实现 ARM 路径；x86 显式拒绝，不安静地“当作支持”。"""
    if architecture is not Architecture.AARCH64:
        raise ArchitectureMismatchError(
            f"architecture {architecture.value} is not implemented in the initial release; "
            "only aarch64 controllers are supported",
            stage="architecture",
        )
    return architecture


__all__ = [
    "UNAME_TO_ARCHITECTURE",
    "ensure_supported_architecture",
    "parse_uname_machine",
]
