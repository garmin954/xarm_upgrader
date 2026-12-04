"""固件代际探测与 SSH 凭据选择。

不同固件代际的控制器 SSH 密码不同：

* 新固件：18330 端口有 ``UFACTORY`` 服务，发送 ``UFACTORY`` 后返回非空；
* 老固件 / 出厂默认：18330 无响应。

**凭据策略（2026-12-04，项目负责人明确要求）**：密码固定在本模块内，
不再读取环境变量。这**有意覆盖** ``AGENTS.md`` 第 12 条（不得记录凭证）
与第 17 条（不得移植硬编码密码）；决定与影响记录在
``docs/CONFIGURATION.md`` 与 ``CHANGELOG.md``。

仍然保留的保护：

* 密码只允许出现在本模块；其它源码、配置、文档、日志不得包含；
* ``SshConfig`` 继续拒绝 ``password`` / ``secret`` 等配置键；
* 传输层、异常与日志继续脱敏，``repr(session)`` 不含密码。

本模块只做**只读探测**，不发送密码、不做认证。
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
    """返回当前设备应使用的密码。

    保留这个函数是为了让调用方只依赖"代际 → 密码"这一语义；将来若改成
    本地文件或密钥环，只需要改这里，不动会话层。
    """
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
