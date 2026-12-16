"""固件安装器的单元测试。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import TransferError
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.firmware.installer import (
    INSTALL_SCRIPT,
    REMOTE_PACKAGE_NAME,
    REMOTE_SCRIPT_PATH,
    REMOTE_WORK_DIR,
    REMOTE_X86_INIT_SCRIPT,
    REMOTE_X86_INIT_TMP,
    X86_INIT_SCRIPT,
    FirmwareInstaller,
)


class FakeDevice:
    """记录上传与命令调用，可注入失败。"""

    def __init__(self) -> None:
        self.uploads: list[tuple[Path, str]] = []
        self.uploaded_payloads: list[bytes] = []
        self.commands: list[str] = []
        self.command_sudo: list[bool] = []
        self.fail_upload = False
        self.fail_command_contains: str | None = None
        self.fail_chmod = False
        self.remote_log = ""

    def upload_file(self, local_path: Path, remote_path: str, *, timeout_s: float) -> None:
        del timeout_s
        if self.fail_upload:
            raise TransferError("upload failed", stage="transfer")
        self.uploads.append((Path(local_path), remote_path))
        # 在临时目录被删除前保存内容，供行尾回归检查。
        self.uploaded_payloads.append(Path(local_path).read_bytes())

    def execute_command(
        self, command: str, *, timeout_s: float, sudo: bool = False
    ) -> RemoteCommandResult:
        del timeout_s
        self.commands.append(command)
        self.command_sudo.append(sudo)
        if command.startswith("tail "):
            return RemoteCommandResult(exit_status=0, stdout=self.remote_log)
        if self.fail_chmod and command.startswith("chmod"):
            return RemoteCommandResult(exit_status=1, stderr="chmod failed")
        if self.fail_command_contains and command.startswith(self.fail_command_contains):
            return RemoteCommandResult(exit_status=1, stderr="script failed")
        return RemoteCommandResult(exit_status=0)


class FakeCancellation:
    """始终未取消的取消检查。"""

    @property
    def is_cancelled(self) -> bool:
        return False

    def raise_if_cancelled(self, stage: str) -> None:
        del stage


def _device_info(**overrides: object) -> DeviceInfo:
    values: dict[str, object] = {
        "ip": "192.168.1.76",
        "arm_sn": "XI130504F56A13",
        "arm_model": ArmModel.XI1305,
        "controller_sn": "DG100022050L01",
        "controller_model": ControllerModel.DG1000,
        "architecture": Architecture.AARCH64,
        "axis_count": 6,
        "device_type": 6,
    }
    values.update(overrides)
    return DeviceInfo(**values)  # type: ignore[arg-type]


def _context(tmp_path: Path, **overrides: object) -> UpgradeContext:
    values: dict[str, object] = {
        "device": _device_info(),
        "versions": DeviceVersions(),
        "target_version": Version.parse("2.8.2"),
        "package_root": tmp_path,
        "flash_tool_dir": tmp_path,
        "command_timeout_s": 60.0,
        "transfer_timeout_s": 120.0,
        "driver_retry": 0,
        "cancellation": FakeCancellation(),
    }
    values.update(overrides)
    return UpgradeContext(**values)  # type: ignore[arg-type]


def _package(tmp_path: Path, *, architecture: str = "aarch64") -> Package:
    path = tmp_path / f"xarmcontroller-{architecture}-2.8.2.tar.gz"
    path.write_bytes(b"fake")
    return Package(item=UpgradeItemType.FIRMWARE, version=Version.parse("2.8.2"), path=path)


def _x86_context(tmp_path: Path, **overrides: object) -> UpgradeContext:
    return _context(
        tmp_path,
        device=_device_info(architecture=Architecture.X86_64),
        **overrides,
    )


def test_install_uploads_package_script_and_runs(tmp_path: Path) -> None:
    """成功路径：上传包、上传脚本、执行脚本、清理脚本。"""
    device = FakeDevice()
    report = FirmwareInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.error_code is None
    assert report.failure_step is None
    assert report.requires_reboot_verification is True
    assert [step.name for step in report.steps] == [
        "check_package",
        "upload_package",
        "upload_script",
        "run_install",
    ]
    remote_paths = [remote for _, remote in device.uploads]
    assert f"{REMOTE_WORK_DIR}/{REMOTE_PACKAGE_NAME}" in remote_paths
    assert REMOTE_SCRIPT_PATH in remote_paths
    assert any(cmd.startswith(REMOTE_SCRIPT_PATH) for cmd in device.commands)
    assert any(cmd.startswith("rm -f") for cmd in device.commands)


def test_install_script_uses_lf_line_endings(tmp_path: Path) -> None:
    """上传的脚本必须是 LF；Windows 默认 CRLF 会让远端 shebang 变成 /bin/bash^M。"""
    device = FakeDevice()
    FirmwareInstaller().install(device, _context(tmp_path), _package(tmp_path))

    index = [remote for _, remote in device.uploads].index(REMOTE_SCRIPT_PATH)
    payload = device.uploaded_payloads[index]
    assert b"\r\n" not in payload
    assert payload.startswith(b"#!/bin/bash\n")


def test_install_uses_device_axis_and_type_not_config(tmp_path: Path) -> None:
    """安装命令的轴数与机型必须来自设备信息。"""
    device = FakeDevice()
    FirmwareInstaller().install(
        device,
        _context(tmp_path, device=_device_info(axis_count=7, device_type=8)),
        _package(tmp_path),
    )

    install_cmd = next(c for c in device.commands if c.startswith(REMOTE_SCRIPT_PATH))
    assert install_cmd.endswith(" 7 8")


def test_install_refuses_missing_device_type(tmp_path: Path) -> None:
    """device_type 未读取时拒绝安装，不使用配置默认值。"""
    device = FakeDevice()
    report = FirmwareInstaller().install(
        device,
        _context(tmp_path, device=_device_info(device_type=None)),
        _package(tmp_path),
    )

    assert report.failure_step == "validate_identity"
    assert device.uploads == []


def test_install_refuses_missing_package(tmp_path: Path) -> None:
    device = FakeDevice()
    missing = Package(
        item=UpgradeItemType.FIRMWARE,
        version=Version.parse("2.8.2"),
        path=tmp_path / "missing.tar.gz",
    )

    report = FirmwareInstaller().install(device, _context(tmp_path), missing)

    assert report.failure_step == "check_package"
    assert report.error_code is ErrorCode.FIRMWARE_INSTALL_FAILED


def test_install_reports_upload_failure(tmp_path: Path) -> None:
    device = FakeDevice()
    device.fail_upload = True

    report = FirmwareInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.error_code is ErrorCode.TRANSFER_FAILED
    assert report.failure_step == "transfer"


def test_install_reports_chmod_failure(tmp_path: Path) -> None:
    device = FakeDevice()
    device.fail_chmod = True

    report = FirmwareInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.error_code is ErrorCode.REMOTE_COMMAND_FAILED
    assert report.failure_step == "upload_script"


def test_install_reports_script_failure(tmp_path: Path) -> None:
    device = FakeDevice()
    device.fail_command_contains = REMOTE_SCRIPT_PATH

    report = FirmwareInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.error_code is ErrorCode.REMOTE_COMMAND_FAILED
    assert report.failure_step == "run_install"


def test_install_never_uses_echo_to_write_script(tmp_path: Path) -> None:
    """回归：不得用 echo '<脚本>' > file 写脚本。"""
    device = FakeDevice()
    FirmwareInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert not any("echo '" in cmd for cmd in device.commands)
    assert not any("install_firmware.sh" in cmd and ">" in cmd for cmd in device.commands)


def test_install_script_checks_controller_binary() -> None:
    """脚本必须校验包内控制器二进制，缺失时以 1 退出。"""
    assert "controller_is_not_in_pack" not in INSTALL_SCRIPT
    assert "xarm$3-type$4-controller" in INSTALL_SCRIPT
    assert "exit 1" in INSTALL_SCRIPT


def test_install_cleans_up_script_on_failure(tmp_path: Path) -> None:
    """失败时仍要尝试清理远端脚本。"""
    device = FakeDevice()
    device.fail_command_contains = REMOTE_SCRIPT_PATH

    FirmwareInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert any(cmd.startswith("rm -f") for cmd in device.commands)


def test_install_report_has_timestamps(tmp_path: Path) -> None:
    report = FirmwareInstaller().install(FakeDevice(), _context(tmp_path), _package(tmp_path))

    assert isinstance(report.started_at, datetime)
    assert isinstance(report.finished_at, datetime)
    assert report.finished_at >= report.started_at


def test_install_records_remote_log_tail(tmp_path: Path) -> None:
    """固件安装脚本把过程写进远端日志；最终报告要带上脱敏后的尾部。"""
    device = FakeDevice()
    device.remote_log = "\n".join(f"line {i}" for i in range(30)) + "\npassword=hunter2\n"

    report = FirmwareInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert any(command.startswith("tail -n 20") for command in device.commands)
    assert len(report.output_tail) == 20
    assert report.output_tail[-1] == "password=***"
    assert "line 29" in report.output_tail


def test_install_failure_records_remote_log_tail(tmp_path: Path) -> None:
    """安装脚本失败时，远端日志尾部仍要保留，便于现场定位。"""
    device = FakeDevice()
    device.fail_command_contains = REMOTE_SCRIPT_PATH
    device.remote_log = "start install\ncontroller is not in pack, exit"

    report = FirmwareInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.failure_step == "run_install"
    assert "controller is not in pack, exit" in report.output_tail


@pytest.mark.parametrize("field", ["axis_count"])
def test_install_refuses_invalid_axis_count(tmp_path: Path, field: str) -> None:
    device = FakeDevice()
    report = FirmwareInstaller().install(
        device,
        _context(tmp_path, device=_device_info(**{field: 0})),
        _package(tmp_path),
    )

    assert report.failure_step == "validate_identity"
    assert device.uploads == []


def test_install_dry_run_does_not_touch_device(tmp_path: Path) -> None:
    """dry_run 只做本地校验：不上传、不执行命令、不要求重启复检。"""
    device = FakeDevice()
    report = FirmwareInstaller().install(
        device,
        _context(tmp_path, dry_run=True),
        _package(tmp_path),
    )

    assert report.error_code is None
    assert device.uploads == []
    assert device.commands == []
    assert report.requires_reboot_verification is False
    assert [step.name for step in report.steps] == ["check_package"]
    assert any("dry run" in warning for warning in report.warnings)


def test_install_dry_run_still_validates_identity(tmp_path: Path) -> None:
    """dry_run 也不能跳过身份校验。"""
    device = FakeDevice()
    report = FirmwareInstaller().install(
        device,
        _context(tmp_path, device=_device_info(device_type=None), dry_run=True),
        _package(tmp_path),
    )

    assert report.failure_step == "validate_identity"
    assert device.uploads == []


# ---------------------------------------------------------------------------
# x86_64 开机启动脚本
# ---------------------------------------------------------------------------


def test_x86_install_rewrites_gentoo_init_script(tmp_path: Path) -> None:
    device = FakeDevice()
    report = FirmwareInstaller().install(
        device,
        _x86_context(tmp_path),
        _package(tmp_path, architecture="x86_64"),
    )

    assert report.error_code is None
    assert [step.name for step in report.steps] == [
        "check_package",
        "upload_package",
        "upload_script",
        "run_install",
        "rewrite_init_script",
    ]
    assert REMOTE_X86_INIT_TMP in [remote for _, remote in device.uploads]
    index = [remote for _, remote in device.uploads].index(REMOTE_X86_INIT_TMP)
    payload = device.uploaded_payloads[index]
    assert payload == X86_INIT_SCRIPT.encode()
    assert b"\r\n" not in payload
    assert rb"sudo ./xArmX3-controler -loutesc \n" in payload
    assert f"mv {REMOTE_X86_INIT_TMP} {REMOTE_X86_INIT_SCRIPT}" in device.commands
    assert f"chown root:root {REMOTE_X86_INIT_SCRIPT}" in device.commands
    assert f"chmod 0744 {REMOTE_X86_INIT_SCRIPT}" in device.commands
    for fragment in (
        f"mv {REMOTE_X86_INIT_TMP}",
        f"chown root:root {REMOTE_X86_INIT_SCRIPT}",
        f"chmod 0744 {REMOTE_X86_INIT_SCRIPT}",
    ):
        command = next(c for c in device.commands if c.startswith(fragment))
        assert device.command_sudo[device.commands.index(command)] is True


def test_aarch64_install_does_not_rewrite_boot_script(tmp_path: Path) -> None:
    device = FakeDevice()
    report = FirmwareInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert "rewrite_init_script" not in [step.name for step in report.steps]
    assert REMOTE_X86_INIT_TMP not in [remote for _, remote in device.uploads]
    assert not any("/etc/local.d/" in command for command in device.commands)


def test_x86_rewrite_failure_fails_install_and_cleans_temp(tmp_path: Path) -> None:
    device = FakeDevice()
    device.fail_command_contains = f"mv {REMOTE_X86_INIT_TMP}"

    report = FirmwareInstaller().install(
        device,
        _x86_context(tmp_path),
        _package(tmp_path, architecture="x86_64"),
    )

    assert report.error_code is ErrorCode.REMOTE_COMMAND_FAILED
    assert report.failure_step == "rewrite_init_script"
    assert f"rm -f {REMOTE_X86_INIT_TMP}" in device.commands
