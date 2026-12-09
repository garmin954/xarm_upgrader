"""控制器架构读取。

架构决定包文件名（``xarmcontroller-aarch64-2.8.2.tar.gz`` vs ``...-x86_64-...``），
选错会直接传错包，所以必须从设备读取，不能从型号或配置推断。

**主依据**：SSH ``uname -m``。旧项目没有这个调用，它用 18330 端口是否响应
来同时判定架构和密码（``common/transport/ssh.py:85-109``），把两件事耦合在
一起。本模块只回答架构；密码选择在
``infrastructure/ssh/credentials.py``。

**交叉校验**：18330 有响应说明控制器跑的是新固件服务，新固件只在 ARM 控制器
（如 DG1000）上出现，因此"18330 有响应 + ``uname -m`` 报 x86_64"是明确矛盾，
必须阻断。反过来，18330 **无**响应不能推断为 x86：老固件的 ARM 控制器同样
没有该服务。所以这是一条单向校验，不是双向互斥。

初版只支持 ``aarch64``；读到 ``x86_64`` 时由上层按"x86 路径未实现"阻断。
"""

from __future__ import annotations

from collections.abc import Callable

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

#: 读取 ``uname -m`` 的固定命令；不拼接任何参数。
UNAME_COMMAND = "uname -m"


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


def read_architecture(
    run_command: Callable[[str], str],
    *,
    new_firmware_probe: Callable[[], bool] | None = None,
) -> Architecture:
    """执行 ``uname -m`` 读取架构，可选地与 18330 探测做交叉校验。

    ``run_command`` 接收完整命令并返回 stdout；调用方负责超时与 sudo 策略。
    ``new_firmware_probe`` 是对 ``credentials.is_new_firmware`` 的封装，返回
    ``True`` 表示 18330 有响应。为 ``None`` 时跳过交叉校验。
    """
    output = run_command(UNAME_COMMAND)
    architecture = parse_uname_machine(output)

    if (
        new_firmware_probe is not None
        and new_firmware_probe()
        # 18330 有响应 = 新固件 = ARM 控制器；与 x86_64 冲突时阻断。
        and architecture is not Architecture.AARCH64
    ):
        raise ArchitectureMismatchError(
            "SSH uname -m reports "
            f"{architecture.value} but the 18330 firmware service responded; "
            "the probes disagree, refusing to choose a package",
            stage="architecture",
        )
    return architecture


def ensure_supported_architecture(architecture: Architecture) -> Architecture:
    """初版只实现 ARM 路径；x86 显式拒绝，不安静地"当作支持"。"""
    if architecture is not Architecture.AARCH64:
        raise ArchitectureMismatchError(
            f"architecture {architecture.value} is not implemented in the initial release; "
            "only aarch64 controllers are supported",
            stage="architecture",
        )
    return architecture


__all__ = [
    "UNAME_COMMAND",
    "UNAME_TO_ARCHITECTURE",
    "ensure_supported_architecture",
    "parse_uname_machine",
    "read_architecture",
]
