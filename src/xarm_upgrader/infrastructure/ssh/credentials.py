"""固件代际探测与 SSH 凭据选择。

不同固件代际的控制器 SSH 密码不同：

* 新固件：18330 端口有 ``UFACTORY`` 服务，发送 ``UFACTORY`` 后返回非空；
* 老固件 / 出厂默认：18330 无响应。

本模块只做**只读探测**，不发送密码、不做认证。探测结果用于选择应使用
哪个环境变量，密码值始终来自操作员 shell 环境，不进代码、配置或日志。

旧项目在探测成功时直接把硬编码密码赋给连接（``ssh.py:120-125``），并把
18330 探测与架构判断混在一起。这里两者解耦：探测只回答“用哪套凭据”，
架构由 SSH ``uname -m`` 单独确认。
"""

from __future__ import annotations

import os
import socket
from collections.abc import Mapping

from xarm_upgrader.config.models import SshConfig
from xarm_upgrader.domain.exceptions import ConfigurationError

NEW_FIRMWARE_PROBE_PORT = 18330
NEW_FIRMWARE_PROBE_PAYLOAD = b"UFACTORY"
NEW_FIRMWARE_PROBE_TIMEOUT_S = 3.0
_PROBE_RESPONSE_BYTES = 1024


def is_new_firmware(ip: str, *, timeout_s: float = NEW_FIRMWARE_PROBE_TIMEOUT_S) -> bool:
    """探测 18330 端口是否存在 ``UFACTORY`` 服务。

    返回 ``True`` 表示新固件（应使用 ``password_env``）；
    ``False`` 表示老固件或服务不可达（应使用 ``password_env_legacy``）。

    探测失败不抛异常：无法确认时按老固件处理，由认证失败给出明确错误。
    """
    if timeout_s <= 0:
        raise ConfigurationError(
            f"probe timeout must be positive, got {timeout_s}",
            stage="ssh",
        )
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout_s)
            sock.connect((ip, NEW_FIRMWARE_PROBE_PORT))
            sock.send(NEW_FIRMWARE_PROBE_PAYLOAD)
            return bool(sock.recv(_PROBE_RESPONSE_BYTES))
    except OSError:
        return False


def select_password_env(ssh: SshConfig, *, new_firmware: bool) -> str:
    """按固件代际选择密码环境变量名。"""
    return ssh.password_env if new_firmware else ssh.password_env_legacy


def resolve_password(
    ssh: SshConfig,
    *,
    new_firmware: bool,
    environ: Mapping[str, str] | None = None,
) -> str:
    """从环境变量解析当前设备应使用的密码。

    缺少变量时抛 ``ConfigurationError``，消息只包含变量名，不包含任何
    密码内容。
    """
    source = os.environ if environ is None else environ
    env_name = select_password_env(ssh, new_firmware=new_firmware)
    password = source.get(env_name, "")
    if not password:
        generation = "new firmware" if new_firmware else "legacy firmware"
        raise ConfigurationError(
            f"SSH password environment variable {env_name} is not set "
            f"(detected {generation}); export it before running",
            stage="ssh",
        )
    return password


__all__ = [
    "NEW_FIRMWARE_PROBE_PORT",
    "NEW_FIRMWARE_PROBE_TIMEOUT_S",
    "is_new_firmware",
    "resolve_password",
    "select_password_env",
]
