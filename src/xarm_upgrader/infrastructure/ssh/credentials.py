"""固件代际探测与 SSH 凭据选择。

新固件在 18330 端口有 ``UFACTORY`` 服务，发送 ``UFACTORY`` 后返回非空；
老固件或出厂默认无响应。密码固定在本模块内，不读取环境变量。

保护措施：密码只允许出现在本模块；``SshConfig`` 继续拒绝 ``password`` /
``secret`` 等配置键；传输层、异常与日志继续脱敏。本模块只做只读探测，
不发送密码、不做认证。
"""

from __future__ import annotations

import socket

from xarm_upgrader.domain.exceptions import ConfigurationError

NEW_FIRMWARE_PROBE_PORT = 18330
NEW_FIRMWARE_PROBE_PAYLOAD = b"UFACTORY"
NEW_FIRMWARE_PROBE_TIMEOUT_S = 3.0
_PROBE_RESPONSE_BYTES = 1024

#: 新固件（18330 有 UFACTORY 服务）的 SSH 密码。
NEW_FIRMWARE_PASSWORD = "Pwzw3910-="
#: 出厂默认 / 老固件的 SSH 密码。
LEGACY_FIRMWARE_PASSWORD = "xuf"


def is_new_firmware(ip: str, *, timeout_s: float = NEW_FIRMWARE_PROBE_TIMEOUT_S) -> bool:
    """探测 18330 端口是否存在 ``UFACTORY`` 服务。

    返回 ``True`` 表示新固件；``False`` 表示老固件或服务不可达。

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


def select_password(*, new_firmware: bool) -> str:
    """按固件代际选择固定密码。"""
    return NEW_FIRMWARE_PASSWORD if new_firmware else LEGACY_FIRMWARE_PASSWORD


def resolve_password(*, new_firmware: bool) -> str:
    """返回当前设备应使用的密码；调用方只依赖"代际 → 密码"这一语义。"""
    return select_password(new_firmware=new_firmware)


__all__ = [
    "LEGACY_FIRMWARE_PASSWORD",
    "NEW_FIRMWARE_PASSWORD",
    "NEW_FIRMWARE_PROBE_PORT",
    "NEW_FIRMWARE_PROBE_TIMEOUT_S",
    "is_new_firmware",
    "resolve_password",
    "select_password",
]
