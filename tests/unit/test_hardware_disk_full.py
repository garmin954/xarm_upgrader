"""``scripts/hardware_disk_full.py`` 的离线测试。

全部使用假会话与假安装器：不连接设备、不写 /dev/full、不执行 sudo。
"""

from __future__ import annotations

import importlib.util
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import RemoteCommandError, TransferError
from xarm_upgrader.domain.models.upgrade import InstallReport, InstallStep

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_disk_full.py"


def _load_script() -> types.ModuleType:
    """按文件路径加载诊断脚本，避免 scripts 变成包。"""
    spec = importlib.util.spec_from_file_location("h29_probe", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["h29_probe"] = module
    spec.loader.exec_module(module)
    return module


h29 = _load_script()


class FakeSession:
    """记录命令与锁操作，并模拟 /dev/full 的 ENOSPC 上传失败。"""

    def __init__(self, *, dev_full_writable: bool = True) -> None:
        self.ip = "192.168.1.76"
        self.dev_full_writable = dev_full_writable
        self.commands: list[str] = []
        self.uploads: list[str] = []
        self.lock_acquired = 0
        self.lock_released = 0
        self.closed = False

    def connect(self, timeout_s: float) -> None:
        self.connect_timeout = timeout_s

    def read_architecture(self) -> Architecture:
        return Architecture.AARCH64

    def read_identity(self) -> Any:
        return types.SimpleNamespace(
            ip=self.ip,
            arm_sn="SN-TEST",
            axis_count=6,
            device_type=7,
        )

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> Any:
        del timeout_s, sudo
        self.commands.append(command)
        if "test -w /dev/full" in command:
            text = "writable" if self.dev_full_writable else "not-writable"
        elif "dd if=/dev/zero" in command:
            text = "dd: error writing '/dev/full': No space left on device\nrc=1"
        elif "test -c /dev/full" in command:
            text = "char"
        elif "stat -c" in command:
            text = "215229 1765000000"
        elif "test -e" in command:
            text = "absent"
        else:
            text = ""
        return types.SimpleNamespace(exit_status=0, stdout=text, stderr="")

    def upload_file(self, local_path: Path, remote_path: str, *, timeout_s: float) -> None:
        del local_path, timeout_s
        self.uploads.append(remote_path)
        if remote_path == h29.TEST_PACKAGE_PATH:
            raise TransferError(
                "upload of pkg to /dev/full failed: [Errno 28] No space left on device",
                stage="ssh",
            )

    def acquire_upgrade_lock(self) -> None:
        self.lock_acquired += 1

    def release_upgrade_lock(self) -> None:
        self.lock_released += 1

    def close(self) -> None:
        self.closed = True


class FakeFactory:
    def __init__(self, session: FakeSession) -> None:
        self.session = session

    def open(self, ip: str, *, config: Any) -> FakeSession:
        del ip, config
        return self.session


class FakeInstaller:
    """复现安装器在首次上传就收到 ENOSPC 时的返回结构。"""

    def __init__(self) -> None:
        self.calls: list[Any] = []

    def install(self, device: Any, context: Any, package: Any) -> InstallReport:
        self.calls.append((device, context, package))
        steps = [InstallStep(name="check_package")]
        try:
            device.upload_file(
                package.path,
                h29.TEST_PACKAGE_PATH,
                timeout_s=context.transfer_timeout_s,
            )
        except TransferError as exc:
            return InstallReport(
                item=UpgradeItemType.FIRMWARE,
                started_at=datetime.now(timezone.utc),
                finished_at=datetime.now(timezone.utc),
                package_path=package.path,
                steps=tuple(steps),
                failure_step=exc.stage,
                error_code=exc.code,
                reason=str(exc),
            )
        return InstallReport(
            item=UpgradeItemType.FIRMWARE,
            started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
            package_path=package.path,
            steps=tuple(steps),
        )


@pytest.fixture
def config(tmp_path: Path) -> Any:
    source = Path(__file__).resolve().parents[2] / "upgrade_config.ini"
    target = tmp_path / "upgrade_config.ini"
    target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    return load_config(target)


def _package(tmp_path: Path) -> Path:
    path = tmp_path / "firmware.tar.gz"
    path.write_bytes(b"x" * 1024)
    return path


def _success_kwargs() -> dict[str, Any]:
    return {
        "failure_step": "ssh",
        "error_code": ErrorCode.TRANSFER_FAILED.value,
        "step_names": ["check_package"],
        "reason": "upload failed: No space left on device",
        "install_log_before": "215229 1765000000",
        "install_log_after": "215229 1765000000",
        "script_present_after": False,
        "dev_full_present": True,
        "enospc_confirmed": True,
        "lock_present_after": False,
        "commands": [f"rm -f {h29.TEST_SCRIPT_PATH}"],
        "uploads": [h29.TEST_PACKAGE_PATH],
    }


def test_evaluate_accepts_enospc_before_install() -> None:
    """上传收到 ENOSPC、安装未开始、清理完成 → 通过。"""
    checks = h29.evaluate_result(**_success_kwargs())

    assert checks["transfer_failed"] is True
    assert checks["install_not_started"] is True
    assert checks["upload_reached_enospc_target"] is True
    assert checks["succeeded"] is True


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("failure_step", None),
        ("error_code", ErrorCode.FIRMWARE_INSTALL_FAILED.value),
        ("step_names", ["check_package", "upload_package", "run_install"]),
        ("install_log_after", "215230 1765000001"),
        ("script_present_after", True),
        ("dev_full_present", False),
        ("enospc_confirmed", False),
        ("lock_present_after", True),
        ("commands", ["reboot"]),
        ("commands", ["python3 flash.py 7 1 0 600"]),
        ("uploads", ["/home/uf/xArm/tmp-xArmController"]),
    ],
)
def test_evaluate_rejects_each_failure(field: str, value: Any) -> None:
    """任一判据不满足都必须判失败。"""
    kwargs = _success_kwargs()
    kwargs[field] = value

    assert h29.evaluate_result(**kwargs)["succeeded"] is False


def test_probe_marks_enospc_and_never_runs_install(config: Any, tmp_path: Path) -> None:
    """完整假流程：只上传到 /dev/full，安装器返回传输失败 → 通过。"""
    session = FakeSession()
    installer = FakeInstaller()

    report = h29.probe(
        "192.168.1.76",
        config,
        package_path=_package(tmp_path),
        session_factory=FakeFactory(session),
        installer=installer,
    )

    assert report["checks"]["succeeded"] is True
    assert session.lock_acquired == 1
    assert session.lock_released == 1
    assert session.uploads == [h29.TEST_PACKAGE_PATH]
    assert report["blocked_commands"] == []
    assert installer.calls, "安装器必须被调用一次以走真实失败路径"
    # 恢复安装器模块常量，不能污染其它测试或后续运行。
    assert h29.installer_module.REMOTE_WORK_DIR == "/home/uf/xArm"
    assert h29.installer_module.REMOTE_PACKAGE_NAME == "tmp-xArmController"
    assert h29.installer_module.REMOTE_SCRIPT_PATH == "/home/uf/install_firmware.sh"


def test_probe_refuses_when_dev_full_is_not_writable(config: Any, tmp_path: Path) -> None:
    """无法确认 /dev/full 可写时必须停止，不获取锁、不调用安装器。"""
    session = FakeSession(dev_full_writable=False)
    installer = FakeInstaller()

    report = h29.probe(
        "192.168.1.76",
        config,
        package_path=_package(tmp_path),
        session_factory=FakeFactory(session),
        installer=installer,
    )

    assert report["checks"]["succeeded"] is False
    assert installer.calls == []
    assert session.lock_acquired == 0
    assert session.uploads == []


def test_recording_session_blocks_install_commands() -> None:
    """即使 ENOSPC 没发生，chmod/安装脚本也必须被阻断。"""
    inner = FakeSession()
    recorder = h29.RecordingSession(inner)

    with pytest.raises(RemoteCommandError):
        recorder.execute_command(
            f"chmod a+x {h29.TEST_SCRIPT_PATH}",
            timeout_s=10,
        )

    assert recorder.blocked == [f"chmod a+x {h29.TEST_SCRIPT_PATH}"]
    assert inner.commands == []
