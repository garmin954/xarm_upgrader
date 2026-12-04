"""固件代际探测与 SSH 凭据选择的单元测试。"""

from __future__ import annotations

import socket

import pytest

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


def test_select_password_by_generation() -> None:
    assert credentials.select_password(new_firmware=True) == credentials.NEW_FIRMWARE_PASSWORD
    assert credentials.select_password(new_firmware=False) == credentials.LEGACY_FIRMWARE_PASSWORD


def test_resolve_password_returns_the_fixed_password() -> None:
    """密码是固定值，不再读取环境变量。"""
    assert credentials.resolve_password(new_firmware=True) == credentials.NEW_FIRMWARE_PASSWORD
    assert credentials.resolve_password(new_firmware=False) == credentials.LEGACY_FIRMWARE_PASSWORD


def test_passwords_are_non_empty_and_distinct() -> None:
    new = credentials.NEW_FIRMWARE_PASSWORD
    legacy = credentials.LEGACY_FIRMWARE_PASSWORD

    assert new
    assert legacy
    assert new != legacy, "两代固件的密码必须不同，避免混用凭据"


def test_resolve_password_ignores_the_process_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """即使环境里有同名变量，也不得改变固定密码。"""
    monkeypatch.setenv("XARM_SSH_PASSWORD", "from-environment")

    assert credentials.resolve_password(new_firmware=True) == credentials.NEW_FIRMWARE_PASSWORD
