"""版本读取策略：读取范围、警告升级与严格模式。

Studio 版本通过 WebSocket 读取，协议细节在 ``studio_ws.py``；本模块决定
本次要读哪些模块、读取失败是否阻断，并收敛成 ``DeviceVersions``。同一
读取失败不因入口不同而映射成不同错误码。
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass

from xarm_upgrader.devices.sdk.adapter import XArmSdkAdapter
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import DeviceReadError
from xarm_upgrader.domain.models.device import DeviceVersions
from xarm_upgrader.domain.models.version import Version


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

    ``items`` 限定读取范围，``None`` 表示全部六类；``strict=True`` 时任何
    读取失败（含 Studio）都抛 ``DeviceReadError``，否则 Studio 失败只记
    warning。关节/末端不在范围内时不调用对应 SDK 接口，避免其 code 10
    无谓阻断无关模块。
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
            # 不会因为入口是 session 还是 reader 而映射成不同错误码。
            raise DeviceReadError(
                "strict version read failed: " + "; ".join(result.warnings),
                stage="versions",
            )
        return result


__all__ = ["VersionReadResult", "XArmControllerVersionReader"]
