"""Shared literals and fixture builders for tests.

包夹具必须是**结构完整的真实格式**，不能只写几个字节：``--check`` 现在会
校验固件包与 Studio 包的内容，占位字节会让预检失败，从而把"夹具偷懒"变成
"代码看起来有 bug"。
"""

from __future__ import annotations

import io
import tarfile
from dataclasses import dataclass
from pathlib import Path

from xarm_upgrader.progress import ProgressEvent, render_progress_event

BASE_CONFIG = """\
[common]
ip_file = ips.txt
items = firmware,studio,servo,end_io,safe,pwr
reboot_wait_s = 180
connect_timeout_s = 10
retry = 1
log_dir = log

[Paths]
package_root = packages
flash_tool_dir = tools

[Versions]
firmware_xarm = 2.8.2
studio_xarm = 2.8.2
servo_1305 = 5.0.19
end_io_1305 = 3.1.7
safe_mini = 5.6.15
pwr_mini = 5.6.11
"""

FIRMWARE_PACKAGE = "packages/firmware/xarmcontroller-aarch64-2.8.2.tar.gz"
STUDIO_PACKAGE = "packages/studio/xarmstudio-aarch64-2.8.2.tar.gz"
FLASH_TOOL = "tools/arm_tool.tar.gz"
X86_FLASH_TOOL = "tools/x86_tool.tar.gz"

#: 驱动板 BIN 与烧写工具归档只需要"存在且非空"，内容不被解析。
PLAIN_FILES = (
    "packages/driver/servo/xarm1305/ServoGD32F425App_V5.0.19_debug_20261103.bin",
    "packages/driver/end_io/xarm1305/xArmEndIOApp_V3.1.7_debug_20260811.bin",
    "packages/driver/safe/mini_controller/xArmSafeApp_V5.6.15_debug_20260506.bin",
    "packages/driver/power/mini_controller/xArmPwrApp_V5.6.11_debug_20250703.bin",
    FLASH_TOOL,
    X86_FLASH_TOOL,
)

#: 兼容旧引用；列出全部夹具文件。
PACKAGE_FILES = (FIRMWARE_PACKAGE, STUDIO_PACKAGE, *PLAIN_FILES)


@dataclass(frozen=True, slots=True)
class ProgressRecord:
    """一条被测试收集到的进度日志。"""

    ip: str
    module: str
    level: str
    message: str


class RecordingProgressLogger:
    """收集某一设备/模块上下文的进度消息与结构化事件。"""

    def __init__(
        self,
        records: list[ProgressRecord],
        events: list[ProgressEvent],
        ip: str,
        module: str,
    ) -> None:
        self._records = records
        self._events = events
        self._ip = ip
        self._module = module

    def emit(self, event: ProgressEvent) -> None:
        self._events.append(event)
        self._records.append(
            ProgressRecord(self._ip, self._module, event.level, render_progress_event(event))
        )

    def debug(self, message: str, *args: object) -> None:
        self._append("debug", message, args)

    def info(self, message: str, *args: object) -> None:
        self._append("info", message, args)

    def warning(self, message: str, *args: object) -> None:
        self._append("warning", message, args)

    def error(self, message: str, *args: object) -> None:
        self._append("error", message, args)

    def _append(self, level: str, message: str, args: tuple[object, ...]) -> None:
        rendered = message % args if args else message
        self._records.append(ProgressRecord(self._ip, self._module, level, rendered))


class RecordingProgressReporter:
    """``ProgressReporter`` 的测试实现；不需要配置全局 logging。"""

    def __init__(self) -> None:
        self.records: list[ProgressRecord] = []
        self.events: list[ProgressEvent] = []

    def for_device(self, ip: str, upgrade_module: str = "-") -> RecordingProgressLogger:
        return RecordingProgressLogger(self.records, self.events, ip, upgrade_module)

    def messages(self, *, level: str | None = None) -> list[str]:
        return [record.message for record in self.records if level is None or record.level == level]


def write_firmware_package(
    path: Path,
    *,
    version: str = "2.8.2",
    architecture: str = "aarch64",
    controller_member: str = "xarmcontroller/xarm7-type7-controller",
) -> Path:
    """写出一个结构最小的固件包。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as archive:
        directory = tarfile.TarInfo("xarmcontroller")
        directory.type = tarfile.DIRTYPE
        archive.addfile(directory)

        text = f"v{version}\n".encode()
        info = tarfile.TarInfo("xarmcontroller/version.txt")
        info.size = len(text)
        archive.addfile(info, io.BytesIO(text))

        binary = b"\x00" * 64
        info = tarfile.TarInfo(controller_member)
        info.size = len(binary)
        archive.addfile(info, io.BytesIO(binary))
    return path


def write_studio_package(path: Path, *, version: str = "2.8.2") -> Path:
    """写出一个结构最小的双层 Studio 包。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    inner_buffer = io.BytesIO()
    with tarfile.open(fileobj=inner_buffer, mode="w") as inner:
        for name in (
            "xarm/software/python/bin/python",
            "xarm/software/xarmcore/xarmcore",
            "xarm/software/xarmdaemon/xarmdaemon",
            "xarm/software/xarmjedi/xarm_jedi.py",
        ):
            data = b"studio-binary"
            info = tarfile.TarInfo(name)
            info.size = len(data)
            inner.addfile(info, io.BytesIO(data))
    inner_bytes = inner_buffer.getvalue()

    with tarfile.open(path, "w:gz") as outer:
        text = version.encode()
        info = tarfile.TarInfo("linux/version.txt")
        info.size = len(text)
        outer.addfile(info, io.BytesIO(text))

        info = tarfile.TarInfo("linux/xarm.tar.gz")
        info.size = len(inner_bytes)
        outer.addfile(info, io.BytesIO(inner_bytes))
    return path
