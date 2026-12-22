"""``StudioUpgrader`` 的统一接口接线测试。

安装细节见 ``test_studio_installer.py``（23 例，含回滚与备份缺陷回归）。
这里只验证外观层的三件事：实现 ``BaseUpgrader``、把会话转交给安装器、
不重启控制器。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, InstallStep, UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.base import BaseUpgrader
from xarm_upgrader.upgrades.studio import StudioUpgrader


class _NeverCancelled:
    @property
    def is_cancelled(self) -> bool:
        return False

    def raise_if_cancelled(self, stage: str) -> None:
        del stage


def _context(tmp_path: Path) -> UpgradeContext:
    return UpgradeContext(
        device=DeviceInfo(
            ip="192.168.1.76",
            arm_sn="XS130512345678",
            arm_model=ArmModel.XS1305,
            controller_sn="DG100022050L01",
            controller_model=ControllerModel.DG1000,
            architecture=Architecture.AARCH64,
            axis_count=7,
            device_type=7,
        ),
        versions=DeviceVersions(studio=Version.parse("2.7.9")),
        target_version=Version.parse("2.8.2"),
        package_root=tmp_path / "packages",
        flash_tool_dir=tmp_path / "tools",
        command_timeout_s=60,
        transfer_timeout_s=60,
        driver_retry=0,
        cancellation=_NeverCancelled(),
    )


def _package(tmp_path: Path) -> Package:
    path = tmp_path / "studio.tar.gz"
    path.write_bytes(b"placeholder")
    return Package(
        item=UpgradeItemType.STUDIO,
        version=Version.parse("2.8.2"),
        path=path,
        sha256="0" * 64,
        size_bytes=path.stat().st_size,
    )


class FakeInstaller:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, Any, Any]] = []

    def install(self, device: Any, context: Any, package: Any) -> InstallReport:
        from datetime import datetime, timezone

        self.calls.append((device, context, package))
        now = datetime.now(timezone.utc)
        return InstallReport(
            item=UpgradeItemType.STUDIO,
            started_at=now,
            finished_at=now,
            package_path=package.path,
            steps=(InstallStep(name="fake"),),
        )


def test_studio_upgrader_is_a_base_upgrader() -> None:
    assert isinstance(StudioUpgrader(), BaseUpgrader)
    assert StudioUpgrader.item is UpgradeItemType.STUDIO


def test_install_delegates_to_the_injected_installer(tmp_path: Path) -> None:
    installer = FakeInstaller()
    upgrader = StudioUpgrader(installer=installer)
    device = object()
    context = _context(tmp_path)
    package = _package(tmp_path)

    report = upgrader.install(device, context, package)

    assert report.item is UpgradeItemType.STUDIO
    assert installer.calls == [(device, context, package)]


def test_install_does_not_reboot(tmp_path: Path) -> None:
    class RebootForbidden:
        def __getattr__(self, name: str) -> Any:
            if name == "reboot":
                raise AssertionError("upgrader must not reboot the controller")
            raise AttributeError(name)

    StudioUpgrader(installer=FakeInstaller()).install(
        RebootForbidden(), _context(tmp_path), _package(tmp_path)
    )


def test_default_construction_uses_a_real_installer() -> None:
    assert StudioUpgrader()._installer is not None


def test_install_does_not_call_after_verification_cleanup(tmp_path: Path) -> None:
    """安装阶段不调用 after_verification；早清理由安装器内部独立步骤完成。"""

    class CleanupForbidden(FakeInstaller):
        def after_verification(self, device: Any, context: Any) -> Any:
            raise AssertionError("install must not call after_verification cleanup")

    upgrader = StudioUpgrader(installer=CleanupForbidden())
    upgrader.install(object(), _context(tmp_path), _package(tmp_path))


def test_cleanup_delegates_to_after_verification(tmp_path: Path) -> None:
    """外观层只负责把复检后清理转交给安装器的 after_verification()。"""

    class CleanupInstaller(FakeInstaller):
        def __init__(self) -> None:
            super().__init__()
            self.cleanup_calls: list[tuple[Any, Any]] = []

        def after_verification(self, device: Any, context: Any) -> tuple[InstallStep, ...]:
            self.cleanup_calls.append((device, context))
            return (InstallStep(name="cleanup_backup"),)

    installer = CleanupInstaller()
    upgrader = StudioUpgrader(installer=installer)
    device = object()
    context = _context(tmp_path)

    steps = upgrader.cleanup_after_verification(device, context)

    assert installer.cleanup_calls == [(device, context)]
    assert [step.name for step in steps] == ["cleanup_backup"]
