"""DG1000 版本读取。

把 SDK 适配器与 SSH 读取的结果组装成 ``DeviceVersions``：

* 固件版本：``version_number``；
* 关节驱动：按 ``axis`` 逐轴读取；
* 末端驱动：``get_tgpio_version()``；
* 电源 / 安全：``get_power_board_version()`` 前三位 / 后三位；
* Studio：SSH 读取 ``/home/uf/.UFACTORY/xarm/config/xarm_config.json``
  的 ``version`` 字段。

读取失败一律抛 ``DeviceReadError`` 或 ``VerificationError``，不把失败值
当作“无需升级”。Studio 读取是可选的：未启用 Studio 模块时传
``studio_reader=None``，不会因为读不到 Studio 版本而阻断其他模块。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

from xarm_upgrader.devices.sdk.adapter import XArmSdkAdapter
from xarm_upgrader.domain.exceptions import DeviceReadError, VerificationError
from xarm_upgrader.domain.models.device import DeviceVersions
from xarm_upgrader.domain.models.version import Version

STUDIO_CONFIG_PATH = "/home/uf/.UFACTORY/xarm/config/xarm_config.json"


def parse_studio_config(text: str) -> Version:
    """从 Studio 配置文件文本中解析 ``version`` 字段。

    旧项目用 ``json.loads(data, encoding='utf-8')``，在 Python 3.9+ 会报错；
    这里只接受已解码的字符串。缺少 ``version`` 或值不可解析时抛
    ``DeviceReadError``，不猜测版本。
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DeviceReadError(
            f"Studio config is not valid JSON: {exc}",
            stage="versions",
            cause=exc,
        ) from exc
    if not isinstance(data, dict):
        raise DeviceReadError(
            f"Studio config root is not an object: {type(data).__name__}",
            stage="versions",
        )
    raw_version = data.get("version")
    if not isinstance(raw_version, str) or not raw_version.strip():
        raise DeviceReadError(
            f"Studio config has no usable 'version' field: {raw_version!r}",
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
    （目前只有 Studio），调用方据此决定是否阻断。
    """

    versions: DeviceVersions
    warnings: tuple[str, ...] = ()


class Dg1000VersionReader:
    """读取 DG1000 的六类版本。"""

    def __init__(self, adapter: XArmSdkAdapter) -> None:
        self._adapter = adapter

    def read(self, *, studio_reader: Callable[[], str] | None = None) -> VersionReadResult:
        """读取固件与四类驱动版本；可选读取 Studio。

        ``studio_reader`` 返回 Studio 配置文件文本；为 ``None`` 时跳过
        Studio。Studio 读取失败不阻断其他模块，只记录警告。
        """
        warnings: list[str] = []
        studio: Version | None = None
        if studio_reader is not None:
            try:
                studio = parse_studio_config(studio_reader())
            except DeviceReadError as exc:
                warnings.append(str(exc))

        # 电源/安全来自同一次 SDK 读取，只调用一次，避免重复往返
        pwr, safe = self._adapter.read_power_and_safe_versions()
        versions = DeviceVersions(
            firmware=self._adapter.read_firmware_version(),
            studio=studio,
            servo=self._adapter.read_servo_versions(),
            end_io=self._adapter.read_end_io_version(),
            safe=safe,
            pwr=pwr,
        )
        return VersionReadResult(versions=versions, warnings=tuple(warnings))

    def read_strict(self, *, studio_reader: Callable[[], str] | None = None) -> DeviceVersions:
        """读取全部版本；任何失败（含 Studio）都抛异常。

        用于重启后复检：此时不允许把读取失败当作“无需升级”。
        """
        result = self.read(studio_reader=studio_reader)
        if result.warnings:
            raise VerificationError(
                "version verification failed: " + "; ".join(result.warnings),
                stage="versions",
            )
        return result.versions


__all__ = [
    "STUDIO_CONFIG_PATH",
    "Dg1000VersionReader",
    "VersionReadResult",
    "parse_studio_config",
]
