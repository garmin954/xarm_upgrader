"""只读设备会话替身，用于计划构建测试。

Phase 2 的验收标准是"可对 Mock 设备生成完整 UpgradePlan，**不执行写操作**"。
因此这个替身把所有写操作（上传、远程命令、重启、加锁/解锁）都实现成
立即失败的断言：一旦 ``build_plan`` 偷偷触碰了写路径，测试立刻报错，
而不是让"没有写操作"停留在人工检查的层面。

读取类方法返回构造时注入的数据，并把调用记录在 ``calls`` 中，便于断言
"先读架构、再读身份、最后读版本"这一顺序。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions

_WRITE_MESSAGE = "preflight must not perform write operations"


class ReadOnlyDeviceSession:
    """满足 ``DeviceSession`` 协议的只读替身。"""

    def __init__(
        self,
        *,
        ip: str,
        architecture: Architecture,
        identity: DeviceInfo,
        versions: DeviceVersions,
        output: Any | None = None,
    ) -> None:
        self._ip = ip
        self._architecture = architecture
        self._identity = identity
        self._versions = versions
        self._output = output
        self.calls: list[str] = []

    @property
    def verification_output(self) -> Any | None:
        """可选的 CO0 控制替身；默认 None。"""
        return self._output

    @property
    def ip(self) -> str:
        return self._ip

    def connect(self, timeout_s: float) -> None:
        del timeout_s
        self.calls.append("connect")

    def close(self) -> None:
        self.calls.append("close")

    def read_identity(self) -> DeviceInfo:
        self.calls.append("read_identity")
        return self._identity

    def read_architecture(self) -> Architecture:
        self.calls.append("read_architecture")
        return self._architecture

    def read_versions(self) -> DeviceVersions:
        self.calls.append("read_versions")
        return self._versions

    def read_strict_versions(self) -> DeviceVersions:
        self.calls.append("read_strict_versions")
        return self._versions

    def upload_file(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
    ) -> None:
        del local_path, remote_path, timeout_s
        raise AssertionError(f"{_WRITE_MESSAGE}: upload_file")

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        del command, timeout_s, sudo
        raise AssertionError(f"{_WRITE_MESSAGE}: execute_command")

    def reboot(self) -> None:
        raise AssertionError(f"{_WRITE_MESSAGE}: reboot")

    def wait_until_ready(self, timeout_s: float) -> bool:
        del timeout_s
        raise AssertionError(f"{_WRITE_MESSAGE}: wait_until_ready")

    def acquire_upgrade_lock(self) -> None:
        raise AssertionError(f"{_WRITE_MESSAGE}: acquire_upgrade_lock")

    def release_upgrade_lock(self) -> None:
        raise AssertionError(f"{_WRITE_MESSAGE}: release_upgrade_lock")


__all__ = ["ReadOnlyDeviceSession"]
