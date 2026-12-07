"""固件包（控制器程序）的结构校验。

移植自 ``xarm_new_product_tool/command/robot_test_cmd.py:64-98``：

* 包名必须匹配 ``xarmcontroller-{architecture}-{version}.tar.gz``；
* tar 内必须含 ``xarmcontroller`` 与 ``xarmcontroller/version.txt``；
* 还必须含该机型对应的控制器二进制，三选一
  （``xarm{axis}-type{type}-controller`` / ``xarm{axis}-controller`` /
  ``xArmController``，最后一个是安装脚本的兜底名字）。

与旧代码的差异：

1. 旧代码在 ``device_type`` 缺失时按 ``robot_type`` 字符串猜（``xArm5``→5、
   ``Lite6``→9、``850``→12、否则取最后一位）。这里要求 ``device_type`` 由
   设备实时读取，缺失直接拒绝。
2. 旧代码用 ``tarfile.open(path, 'r')`` 只支持未压缩 tar；新包可能是 gzip。
   这里用 ``r:*`` 自动识别，与 ``tar -xhf`` 行为一致。
3. 旧代码把版本从文件名切出来但**不校验包内版本**。这里读
   ``xarmcontroller/version.txt`` 并与文件名/目标版本比对——同名不同版本的
   包必须被发现（参见 ``protocol-confirmation.md §8.6`` 的电源包案例）。
4. 只读成员名与 ``version.txt``，不解包、不写磁盘；成员数量设上限。
"""

from __future__ import annotations

import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from xarm_upgrader.domain.exceptions import ResourceValidationError
from xarm_upgrader.domain.models.version import Version

ARCHIVE_ROOT = "xarmcontroller"
VERSION_MEMBER = "xarmcontroller/version.txt"
#: 安装脚本接受的第三个兜底名字（``firmware/installer.py`` 的 ``INSTALL_SCRIPT``）。
GENERIC_CONTROLLER_MEMBER = "xarmcontroller/xArmController"
#: ``version.txt`` 实测内容形如 ``v2.8.2\n``；留出余量但不允许无限读。
_MAX_VERSION_BYTES = 64
_MAX_MEMBERS = 200_000


@dataclass(frozen=True, slots=True)
class FirmwarePackageInfo:
    """固件包中已核实的结构信息。"""

    version: Version
    controller_member: str
    member_count: int


def controller_member_names(axis: int, device_type: int) -> tuple[str, str, str]:
    """返回该机型可接受的三个控制器二进制成员名，按优先级排列。

    与安装脚本的判定顺序一致：``xarm{axis}-type{type}-controller`` →
    ``xarm{axis}-controller`` → ``xArmController``。
    """
    if axis <= 0:
        raise ResourceValidationError(
            f"axis count must be positive, got {axis}",
            stage="firmware_package",
        )
    if device_type <= 0:
        raise ResourceValidationError(
            f"device type must be positive, got {device_type}",
            stage="firmware_package",
        )
    return (
        f"{ARCHIVE_ROOT}/xarm{axis}-type{device_type}-controller",
        f"{ARCHIVE_ROOT}/xarm{axis}-controller",
        GENERIC_CONTROLLER_MEMBER,
    )


def read_firmware_package_info(
    package_path: Path,
    *,
    axis: int,
    device_type: int,
) -> FirmwarePackageInfo:
    """读取并校验固件包结构。

    失败一律抛 ``ResourceValidationError``：包不合规时不得上传或安装。
    """
    path = Path(package_path)
    if path.is_symlink() or not path.is_file():
        raise ResourceValidationError(
            f"firmware package does not exist or is not a regular file: {path}",
            stage="firmware_package",
        )
    accepted = controller_member_names(axis, device_type)

    try:
        with tarfile.open(path, "r:*") as archive:
            names: set[str] = set()
            controller_member: str | None = None
            for count, member in enumerate(archive, start=1):
                if count > _MAX_MEMBERS:
                    raise ResourceValidationError(
                        f"firmware package {path} has more than {_MAX_MEMBERS} members",
                        stage="firmware_package",
                    )
                names.add(member.name)
                if controller_member is None and member.name in accepted and member.isreg():
                    controller_member = member.name
            if ARCHIVE_ROOT not in names:
                raise ResourceValidationError(
                    f"firmware package is missing the {ARCHIVE_ROOT!r} directory: {path}",
                    stage="firmware_package",
                )
            if VERSION_MEMBER not in names:
                raise ResourceValidationError(
                    f"firmware package is missing {VERSION_MEMBER}: {path}",
                    stage="firmware_package",
                )
            if controller_member is None:
                raise ResourceValidationError(
                    f"firmware package {path} has no controller binary for "
                    f"axis={axis}, device_type={device_type}; expected one of {list(accepted)}",
                    stage="firmware_package",
                )
            version = _read_version_member(archive, path)
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ResourceValidationError(
            f"cannot read firmware package {path}: {exc}",
            stage="firmware_package",
            cause=exc,
        ) from exc

    return FirmwarePackageInfo(
        version=version,
        controller_member=controller_member,
        member_count=len(names),
    )


def ensure_package_version_matches(
    info: FirmwarePackageInfo,
    expected: Version,
    *,
    path: Path,
) -> None:
    """要求包内版本与目标版本一致。

    只看文件名会漏掉"同名不同内容"的情况；``version.txt`` 是包内自述，
    两者必须一致。
    """
    if not expected.is_parseable:
        raise ResourceValidationError(
            f"target firmware version {expected.raw!r} is not parseable",
            stage="firmware_package",
        )
    if not info.version.same_as(expected):
        raise ResourceValidationError(
            f"firmware package {path} declares version {info.version.normalized} "
            f"but target is {expected.normalized}; refusing to install",
            stage="firmware_package",
        )


def read_declared_version(package_path: Path) -> Version:
    """只读包内自述版本，不做机型校验。

    预检阶段（``--check``）还不知道设备的 ``device_type``，但仍应确认包结构
    可读、自述版本与配置目标一致。机型二进制是否存在留给设备连接后的
    ``read_firmware_package_info``。
    """
    path = Path(package_path)
    if path.is_symlink() or not path.is_file():
        raise ResourceValidationError(
            f"firmware package does not exist or is not a regular file: {path}",
            stage="firmware_package",
        )
    try:
        with tarfile.open(path, "r:*") as archive:
            if VERSION_MEMBER not in archive.getnames():
                raise ResourceValidationError(
                    f"firmware package is missing {VERSION_MEMBER}: {path}",
                    stage="firmware_package",
                )
            return _read_version_member(archive, path)
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ResourceValidationError(
            f"cannot read firmware package {path}: {exc}",
            stage="firmware_package",
            cause=exc,
        ) from exc


def _read_version_member(archive: tarfile.TarFile, path: Path) -> Version:
    """读取 ``xarmcontroller/version.txt``。

    实测内容为 ``v2.8.2``：带一个 ``v`` 前缀。这里只剥离该前缀，其余保持
    严格解析；无法解析即拒绝，不做"取前三个数字"之类的修补。
    """
    handle: IO[bytes] | None
    try:
        handle = archive.extractfile(VERSION_MEMBER)
    except (KeyError, tarfile.TarError) as exc:
        raise ResourceValidationError(
            f"cannot read {VERSION_MEMBER} from {path}: {exc}",
            stage="firmware_package",
            cause=exc,
        ) from exc
    if handle is None:
        raise ResourceValidationError(
            f"{VERSION_MEMBER} in {path} is not a regular file",
            stage="firmware_package",
        )
    with handle:
        raw = handle.read(_MAX_VERSION_BYTES + 1)
    if len(raw) > _MAX_VERSION_BYTES:
        raise ResourceValidationError(
            f"{VERSION_MEMBER} is unexpectedly large in {path}",
            stage="firmware_package",
        )
    try:
        text = raw.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise ResourceValidationError(
            f"{VERSION_MEMBER} is not valid UTF-8 in {path}",
            stage="firmware_package",
            cause=exc,
        ) from exc
    if not text:
        raise ResourceValidationError(
            f"{VERSION_MEMBER} is empty in {path}",
            stage="firmware_package",
        )
    normalized = text[1:] if text[:1] in {"v", "V"} else text
    if Version.try_parse(normalized).is_parseable:
        return Version.parse(normalized)
    raise ResourceValidationError(
        f"{VERSION_MEMBER} in {path} is not a parseable version: {text!r}",
        stage="firmware_package",
    )


__all__ = [
    "ARCHIVE_ROOT",
    "GENERIC_CONTROLLER_MEMBER",
    "VERSION_MEMBER",
    "FirmwarePackageInfo",
    "controller_member_names",
    "ensure_package_version_matches",
    "read_declared_version",
    "read_firmware_package_info",
]
