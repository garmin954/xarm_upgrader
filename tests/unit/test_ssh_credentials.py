"""固件代际探测与 SSH 凭据选择的单元测试。"""

from __future__ import annotations

import socket
from collections.abc import Iterator

import pytest

from xarm_upgrader.config.models import SshConfig
from xarm_upgrader.domain.exceptions import ConfigurationError
from xarm_upgrader.infrastructure.ssh import credentials


class FakeSocket:
    """模拟 socket，可配置连接成功/失败与响应内容。"""

    def __init__(self, response: bytes = b"", *, fail: bool = False) -> None:
        self.response = response
        self.fail = fail
        self.sent = b""
        self.connected_to: tuple[str, int] | None = None

    def __enter__(self) -> FakeSocket:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def settimeout(self, timeout: float) -> None:
        del timeout

    def connect(self, address: tuple[str, int]) -> None:
        if self.fail:
            raise OSError("connection refused")
        self.connected_to = address

    def send(self, payload: bytes) -> int:
        self.sent += payload
        return len(payload)

    def recv(self, size: int) -> bytes:
        del size
        return self.response


def _patch_socket(monkeypatch: pytest.MonkeyPatch, fake: FakeSocket) -> None:
    monkeypatch.setattr(socket, "socket", lambda *a, **k: fake)


def test_detects_new_firmware_when_service_responds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """18330 返回非空即新固件。"""
    fake = FakeSocket(b"\x01" * 128)
    _patch_socket(monkeypatch, fake)

    assert credentials.is_new_firmware("192.168.1.76") is True
    assert fake.connected_to == ("192.168.1.76", 18330)
    assert fake.sent == b"UFACTORY"


def test_treats_empty_response_as_legacy(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_socket(monkeypatch, FakeSocket(b""))

    assert credentials.is_new_firmware("192.168.1.76") is False


def test_treats_unreachable_port_as_legacy(monkeypatch: pytest.MonkeyPatch) -> None:
    """探测失败不抛异常，按老固件处理。"""
    _patch_socket(monkeypatch, FakeSocket(fail=True))

    assert credentials.is_new_firmware("192.168.1.76") is False


def test_probe_requires_positive_timeout() -> None:
    with pytest.raises(ConfigurationError):
        credentials.is_new_firmware("192.168.1.76", timeout_s=0)


def test_select_password_env_by_generation() -> None:
    ssh = SshConfig(
        password_env="NEW_ENV",
        password_env_legacy="OLD_ENV",
    )

    assert credentials.select_password_env(ssh, new_firmware=True) == "NEW_ENV"
    assert credentials.select_password_env(ssh, new_firmware=False) == "OLD_ENV"


def test_resolve_password_reads_matching_env() -> None:
    ssh = SshConfig(password_env="NEW_ENV", password_env_legacy="OLD_ENV")
    environ = {"NEW_ENV": "new-secret", "OLD_ENV": "old-secret"}

    assert credentials.resolve_password(ssh, new_firmware=True, environ=environ) == "new-secret"
    assert credentials.resolve_password(ssh, new_firmware=False, environ=environ) == "old-secret"


def test_resolve_password_reports_missing_env_without_leaking() -> None:
    """缺少变量时错误只提变量名，不泄露任何密码内容。"""
    ssh = SshConfig(password_env="NEW_ENV", password_env_legacy="OLD_ENV")

    with pytest.raises(ConfigurationError) as caught:
        credentials.resolve_password(ssh, new_firmware=True, environ={})

    message = str(caught.value)
    assert "NEW_ENV" in message
    assert "new firmware" in message
    assert "secret" not in message


def test_resolve_password_never_returns_empty_string() -> None:
    ssh = SshConfig(password_env="NEW_ENV", password_env_legacy="OLD_ENV")

    with pytest.raises(ConfigurationError):
        credentials.resolve_password(
            ssh,
            new_firmware=False,
            environ={"OLD_ENV": ""},
        )


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    yield


def test_default_env_names_are_distinct() -> None:
    """默认配置下两个环境变量名必须不同，避免混用凭据。"""
    ssh = SshConfig()

    assert ssh.password_env != ssh.password_env_legacy
