"""控制器架构读取（设备适配层）。

架构识别与支持范围策略在 ``domain/policies/architecture.py``；本模块只负责
执行 ``uname -m``，并与可选的 18330 端口探测做单向交叉校验。

为兼容既有导入，仍 re-export 纯策略函数；新代码应直接从
``domain.policies.architecture`` 导入。
"""

from __future__ import annotations

from collections.abc import Callable

from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.exceptions import ArchitectureMismatchError
from xarm_upgrader.domain.policies.architecture import (
    UNAME_TO_ARCHITECTURE,
    ensure_supported_architecture,
    parse_uname_machine,
)

#: 读取 ``uname -m`` 的固定命令；不拼接任何参数。
UNAME_COMMAND = "uname -m"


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


__all__ = [
    "UNAME_COMMAND",
    "UNAME_TO_ARCHITECTURE",
    "ensure_supported_architecture",
    "parse_uname_machine",
    "read_architecture",
]
