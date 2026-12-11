"""Studio 版本读取（WebSocket 18333）。

Studio 版本**不在配置文件里**。2026-12-03 实机（XI1305 + DG1000，固件
2.8.2）确认：

* ``xarm_config.json`` 的 ``xArmStudio.version`` 是空字符串；
* ``release_config.json`` 的 ``xArmStudio.version`` 是 2023 年的下载清单
  （``2.0.2``），且该文件在实机上已是损坏的 JSON；
* 正确来源是 Studio 的 WebSocket 服务：``ws://<ip>:18333/ws``，发送
  ``{"cmd": "get_studio_info", "id": 1}``，从 ``id == 1`` 的 response 中
  读取 ``data.version``（实机值 ``2.8.2``）。

旧项目实现见 ``handlers/ws_handler.py:105-157``：连接后循环发送
``get_studio_info``，收到 ``id == 1`` 的响应即取 ``data.version``。
这里改为单次请求，避免旧实现的后台线程与 ``GLOBAL`` 状态。

本模块只做只读查询，不修改 Studio 状态。
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
from collections.abc import Callable, Collection
from dataclasses import dataclass

from xarm_upgrader.devices.sdk.adapter import XArmSdkAdapter
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import DeviceReadError
from xarm_upgrader.domain.models.device import DeviceVersions
from xarm_upgrader.domain.models.version import Version

STUDIO_WS_PORT = 18333
STUDIO_WS_PATH = "/ws"
STUDIO_INFO_CMD = "get_studio_info"
STUDIO_INFO_REQUEST_ID = 1
_DEFAULT_WS_TIMEOUT_S = 10.0
_MAX_FRAME_BYTES = 8 * 1024 * 1024


def _send_text(sock: socket.socket, text: str) -> None:
    """发送一个带掩码的 WebSocket 文本帧（客户端必须掩码）。"""
    payload = text.encode("utf-8")
    header = bytearray([0x81])
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header += struct.pack(">H", length)
    else:
        header.append(0x80 | 127)
        header += struct.pack(">Q", length)
    mask = os.urandom(4)
    header += mask
    masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    sock.sendall(bytes(header) + masked)


class _BufferedSocket:
    """带预读缓冲的 socket 读取器。

    握手响应与第一个 WebSocket 帧可能在同一个 TCP 段里到达。若直接按固定
    长度读握手，会把帧头一起吞掉，导致后续解析错位（实机表现为
    ``0x81`` 出现在 payload 中间）。
    """

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._buffer = bytearray()

    def read_until(self, delimiter: bytes, *, limit: int) -> bytes:
        """读到分隔符为止，返回包含分隔符的内容；多余字节留在缓冲。"""
        while delimiter not in self._buffer:
            chunk = self._sock.recv(4096)
            if not chunk:
                break
            self._buffer += chunk
            if len(self._buffer) > limit:
                raise DeviceReadError(
                    f"response exceeded {limit} bytes before delimiter",
                    stage="versions",
                )
        index = self._buffer.find(delimiter)
        if index < 0:
            data = bytes(self._buffer)
            self._buffer.clear()
            return data
        end = index + len(delimiter)
        data = bytes(self._buffer[:end])
        del self._buffer[:end]
        return data

    def read_exact(self, size: int) -> bytes:
        """精确读取 ``size`` 字节；不足时返回已读部分。"""
        while len(self._buffer) < size:
            chunk = self._sock.recv(max(4096, size - len(self._buffer)))
            if not chunk:
                break
            self._buffer += chunk
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data


def _recv_frame(reader: _BufferedSocket) -> bytes | None:
    """读取一个 WebSocket 帧的载荷；连接关闭时返回 ``None``。

    服务端帧不掩码；这里校验 opcode 并拼接分片。
    """
    payload = bytearray()
    while True:
        header = reader.read_exact(2)
        if len(header) < 2:
            return None
        fin = bool(header[0] & 0x80)
        opcode = header[0] & 0x0F
        masked = bool(header[1] & 0x80)
        length = header[1] & 0x7F
        if length == 126:
            raw = reader.read_exact(2)
            if len(raw) < 2:
                return None
            length = struct.unpack(">H", raw)[0]
        elif length == 127:
            raw = reader.read_exact(8)
            if len(raw) < 8:
                return None
            length = struct.unpack(">Q", raw)[0]
        if length > _MAX_FRAME_BYTES:
            raise DeviceReadError(
                f"Studio WebSocket frame too large: {length} bytes",
                stage="versions",
            )
        mask_key = reader.read_exact(4) if masked else b""
        data = reader.read_exact(length)
        if len(data) < length:
            return None
        if masked:
            data = bytes(byte ^ mask_key[index % 4] for index, byte in enumerate(data))
        # 0x8 = close, 0x9/0xA = ping/pong
        if opcode == 0x8:
            return None
        if opcode in (0x9, 0xA):
            continue
        payload += data
        if fin:
            return bytes(payload)


def read_studio_version(ip: str, *, timeout_s: float = _DEFAULT_WS_TIMEOUT_S) -> Version:
    """通过 Studio WebSocket 读取 Studio 版本。

    发送一次 ``get_studio_info``，等待 ``id == 1`` 的响应并解析
    ``data.version``。超时、连接失败、响应缺失或版本不可解析时抛
    ``DeviceReadError``，不猜测版本。
    """
    if timeout_s <= 0:
        raise DeviceReadError(
            f"Studio WebSocket timeout must be positive, got {timeout_s}",
            stage="versions",
        )
    try:
        sock = socket.create_connection((ip, STUDIO_WS_PORT), timeout=timeout_s)
    except OSError as exc:
        raise DeviceReadError(
            f"cannot connect to Studio WebSocket {ip}:{STUDIO_WS_PORT}: {exc}",
            stage="versions",
            cause=exc,
        ) from exc

    try:
        sock.settimeout(timeout_s)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {STUDIO_WS_PATH} HTTP/1.1\r\n"
            f"Host: {ip}:{STUDIO_WS_PORT}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(handshake.encode("ascii"))
        reader = _BufferedSocket(sock)
        response = reader.read_until(b"\r\n\r\n", limit=64 * 1024)
        if b"101" not in response.split(b"\r\n", 1)[0]:
            raise DeviceReadError(
                f"Studio WebSocket handshake rejected: {response[:80]!r}",
                stage="versions",
            )

        _send_text(
            sock,
            json.dumps({"cmd": STUDIO_INFO_CMD, "id": STUDIO_INFO_REQUEST_ID}),
        )

        # 服务端会先推送若干 report 帧，直到收到 id 匹配的 response
        while True:
            payload = _recv_frame(reader)
            if payload is None:
                raise DeviceReadError(
                    "Studio WebSocket closed before returning studio info",
                    stage="versions",
                )
            try:
                message = json.loads(payload)
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if message.get("type") == "response" and message.get("id") == STUDIO_INFO_REQUEST_ID:
                return _parse_studio_info(message)
    except TimeoutError as exc:
        raise DeviceReadError(
            f"Studio WebSocket timed out after {timeout_s:g}s",
            stage="versions",
            cause=exc,
        ) from exc
    finally:
        sock.close()


def _parse_studio_info(message: dict[str, object]) -> Version:
    """从 ``get_studio_info`` 响应中解析版本。"""
    data = message.get("data")
    if not isinstance(data, dict):
        raise DeviceReadError(
            f"Studio info response has no data object: {message!r}",
            stage="versions",
        )
    raw_version = data.get("version")
    if not isinstance(raw_version, str) or not raw_version.strip():
        raise DeviceReadError(
            f"Studio info has no usable 'version': {raw_version!r}",
            stage="versions",
        )
    version = Version.try_parse(raw_version)
    if not version.is_parseable:
        raise DeviceReadError(
            f"Studio version is not parseable: {raw_version!r}",
            stage="versions",
        )
    return version


@dataclass(frozen=True, slots=True)
class VersionReadResult:
    """一次读取的结果与警告。

    ``versions`` 包含所有成功读取的项；``warnings`` 记录可选模块的失败
    （目前只有 Studio）。非严格模式下调用方据此决定是否阻断；严格模式下
    ``read()`` 不会返回带 warnings 的结果，而是直接抛 ``DeviceReadError``。
    """

    versions: DeviceVersions
    warnings: tuple[str, ...] = ()


class XArmControllerVersionReader:
    """读取 xArm 控制器（当前为 Lite6/DG1000）的版本。

    ``items`` 限定本次读取的模块范围，只读取已启用模块的版本；``None``
    表示读取全部六类，保持既有调用方的行为。关节（Servo）与末端（End IO）
    版本只在对应模块升级时需要：设备处于 state=4（未使能/急停）时
    ``get_servo_version`` 与 ``get_tgpio_version`` 会返回 code 10，若把它
    当成本次升级的前置条件，会无谓阻断 Safe/PWR 等与它们无关的模块。

    读取范围与严格策略都由本模块拥有：``read(strict=True)`` 表示复检模式，
    任何被降级为 warning 的读取失败都会抛 ``DeviceReadError``。调用方不再
    需要区分“session 的严格读取”和“reader 的严格读取”。
    """

    def __init__(
        self,
        adapter: XArmSdkAdapter,
        *,
        items: Collection[UpgradeItemType] | None = None,
    ) -> None:
        self._adapter = adapter
        self._items = None if items is None else frozenset(items)

    def _wanted(self, item: UpgradeItemType) -> bool:
        """返回该模块的版本是否属于本次读取范围。"""
        return self._items is None or item in self._items

    def read(
        self,
        *,
        studio_reader: Callable[[], Version] | None = None,
        strict: bool = False,
    ) -> VersionReadResult:
        """读取本次范围内各模块的版本；可选读取 Studio。

        ``studio_reader`` 返回已解析的 Studio ``Version``；为 ``None`` 或
        Studio 不在读取范围时跳过。Studio 读取失败在非严格模式下不阻断其他
        模块，只记录警告；``strict=True`` 时任何警告都会抛
        ``DeviceReadError``，用于重启后复检。关节/末端不在范围内时不会调用
        对应的 SDK 接口，因此它们的读取失败不会成为其它模块升级的前置条件。
        """
        warnings: list[str] = []
        studio: Version | None = None
        if studio_reader is not None and self._wanted(UpgradeItemType.STUDIO):
            try:
                studio = studio_reader()
            except DeviceReadError as exc:
                warnings.append(str(exc))

        # 电源/安全来自同一次 SDK 读取，只调用一次，避免重复往返。
        # Safe 与 PWR 共用这次读取；只要启用其中之一就需要读取。
        pwr: Version | None = None
        safe: Version | None = None
        if self._wanted(UpgradeItemType.SAFE) or self._wanted(UpgradeItemType.PWR):
            pwr, safe = self._adapter.read_power_and_safe_versions()

        versions = DeviceVersions(
            firmware=(
                self._adapter.read_firmware_version()
                if self._wanted(UpgradeItemType.FIRMWARE)
                else None
            ),
            studio=studio,
            servo=(
                self._adapter.read_servo_versions() if self._wanted(UpgradeItemType.SERVO) else ()
            ),
            end_io=(
                self._adapter.read_end_io_version()
                if self._wanted(UpgradeItemType.END_IO)
                else None
            ),
            safe=safe,
            pwr=pwr,
        )
        result = VersionReadResult(versions=versions, warnings=tuple(warnings))
        if strict and result.warnings:
            # 严格读取与预检共用同一错误族：读取失败一律是 DeviceReadError，
            # 不再因为入口是 session 还是 reader 而映射成不同错误码。
            raise DeviceReadError(
                "strict version read failed: " + "; ".join(result.warnings),
                stage="versions",
            )
        return result


__all__ = [
    "STUDIO_WS_PORT",
    "VersionReadResult",
    "XArmControllerVersionReader",
    "read_studio_version",
]
