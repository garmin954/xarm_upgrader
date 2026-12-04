"""``FirmwareUpgrader`` 的统一接口接线测试。

``FirmwareInstaller`` 的安装细节已有独立测试（``test_firmware_installer.py``）。
这里只验证 Phase 3 的接线：

* 升级器实现 ``BaseUpgrader`` 的 ``install(device, context, package)``；
* 它把工作委托给注入的安装器，自身不新增任何远端操作；
* 仍未实现的模块继续显式抛 ``UpgradeNotImplementedError``，不会"看起来能跑"；
* 升级器本身不重启控制器（重启属于编排层）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.support import FIRMWARE_PACKAGE
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import UpgradeNotImplementedError
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, InstallStep, UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.base import BaseUpgrader
from xarm_upgrader.upgrades.firmware import FirmwareUpgrader
from xarm_upgrader.upgrades.registry import create_upgraders


class _NeverCancelled:
    @property
    def is_cancelled(self) -> bool:
        return False

    def raise_if_cancelled(self, stage: str) -> None:
        del stage


def _device() -> DeviceInfo:
    return DeviceInfo(
        ip="192.168.1.76",
        arm_sn="XS130512345678",
        arm_model=ArmModel.XS1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=Architecture.AARCH64,
        axis_count=7,
        device_type=7,
    )


def _context(tmp_path: Path) -> UpgradeContext:
    return UpgradeContext(
        device=_device(),
        versions=DeviceVersions(firmware=Version.parse("2.7.110")),
        target_version=Version.parse("2.8.2"),
        package_root=tmp_path / "packages",
        flash_tool_dir=tmp_path / "tools",
        command_timeout_s=60,
        transfer_timeout_s=60,
        flash_retry=0,
        cancellation=_NeverCancelled(),
    )


def _package(tmp_path: Path) -> Package:
    path = tmp_path / FIRMWARE_PACKAGE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"placeholder")
    return Package(
        item=UpgradeItemType.FIRMWARE,
        version=Version.parse("2.8.2"),
        path=path,
        sha256="0" * 64,
        size_bytes=path.stat().st_size,
    )


class FakeInstaller:
    """记录调用参数的安装器替身。"""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, Any, Any]] = []

    def install(self, device: Any, context: Any, package: Any) -> InstallReport:
        self.calls.append((device, context, package))
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        return InstallReport(
            item=UpgradeItemType.FIRMWARE,
            started_at=now,
            finished_at=now,
            package_path=package.path,
            steps=(InstallStep(name="fake"),),
        )


def test_firmware_upgrader_is_a_base_upgrader() -> None:
    assert isinstance(FirmwareUpgrader(), BaseUpgrader)
    assert FirmwareUpgrader.item is UpgradeItemType.FIRMWARE


def test_install_delegates_to_the_injected_installer(tmp_path: Path) -> None:
    installer = FakeInstaller()
    upgrader = FirmwareUpgrader(installer=installer)
    device = object()
    context = _context(tmp_path)
    package = _package(tmp_path)

    report = upgrader.install(device, context, package)

    assert report.item is UpgradeItemType.FIRMWARE
    assert installer.calls == [(device, context, package)]


def test_install_does_not_reboot(tmp_path: Path) -> None:
    """重启属于编排层；升级器自己不得调用 ``session.reboot()``。"""

    class RebootForbidden:
        def __getattr__(self, name: str) -> Any:
            if name == "reboot":
                raise AssertionError("upgrader must not reboot the controller")
            raise AttributeError(name)

    upgrader = FirmwareUpgrader(installer=FakeInstaller())
    upgrader.install(RebootForbidden(), _context(tmp_path), _package(tmp_path))


def test_unported_modules_still_refuse_explicitly(tmp_path: Path) -> None:
    """未实现模块必须抛错，不能返回一个"看起来成功"的假报告。

    Phase 3 已接线的模块（Firmware、Studio）不在本断言范围内——它们有各自
    的安装器测试。
    """
    implemented = {UpgradeItemType.FIRMWARE, UpgradeItemType.STUDIO}
    for upgrader in create_upgraders():
        if upgrader.item in implemented:
            continue
        with pytest.raises(UpgradeNotImplementedError):
            upgrader.install(object(), _context(tmp_path), _package(tmp_path))


def test_registry_returns_an_implemented_firmware_upgrader() -> None:
    by_item = {upgrader.item: upgrader for upgrader in create_upgraders()}
    firmware = by_item[UpgradeItemType.FIRMWARE]
    assert isinstance(firmware, FirmwareUpgrader)
    # 默认构造可直接使用，不要求调用方注入
    assert firmware._installer is not None
