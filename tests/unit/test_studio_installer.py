"""Studio 安装器（备份、安装、校验、回滚）的单元测试。

用假设备模拟远端命令与 SFTP；覆盖备份、安装、校验、回滚与失败路径。
"""

from __future__ import annotations

import io
import json
import tarfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from tests.support import RecordingProgressReporter
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import (
    DeviceReadError,
    RemoteCommandError,
    TransferError,
)
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.packages import Package, PackageInspection
from xarm_upgrader.domain.models.upgrade import InstallStep, UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.upgrades.studio.installer import (
    INSTALL_SCRIPT,
    REMOTE_BACKUP_DIR,
    REMOTE_RELEASE_CONFIG,
    REMOTE_SCRIPT_PATH,
    REMOTE_SOFTWARE_DIR,
    STUDIO_INSTALL_TIMEOUT_S,
    X86_DAEMON_START_SCRIPT,
    StudioInstaller,
)
from xarm_upgrader.upgrades.studio.layout import (
    REMOTE_START_SCRIPT,
    REMOTE_X86_DAEMON_SCRIPT,
    REMOTE_X86_DAEMON_TMP,
)
from xarm_upgrader.upgrades.studio.package import KEY_FILES
from xarm_upgrader.upgrades.studio.service import (
    StudioRestartResult,
    StudioService,
)

#: 合成包用的关键文件大小。必须与 tar 成员实际大小一致，否则会命中大小校验。
KEY_SIZES = {"python": 8, "xarmcore": 9, "xarmdaemon": 10, "xarmjedi": 11}

VALID_RELEASE_CONFIG = json.dumps({"xArmStudio": {"version": "2.0.2"}, "version": "2.0.2"})

#: 只匹配执行安装脚本的那条命令；``chmod a+x install_studio.sh`` 也含脚本名。
INSTALL_FAILURE_FRAGMENT = f"{REMOTE_SCRIPT_PATH} /home/uf/.UFACTORY/xarmstudio"


class FakeDevice:
    """记录上传与命令，可按命令片段注入失败。"""

    def __init__(self) -> None:
        self.uploads: list[tuple[Path, str]] = []
        #: 上传内容快照；临时目录在调用返回后即被删除，必须当场读出。
        self.uploaded_bytes: dict[str, bytes] = {}
        self.commands: list[tuple[str, bool]] = []
        self.command_timeouts: list[tuple[str, float]] = []
        self.started_at = datetime.now()
        self.release_config_text = VALID_RELEASE_CONFIG
        self.key_sizes = {relative: KEY_SIZES[name] for name, (relative, _) in KEY_FILES.items()}
        self.fail_upload = False
        self.fail_on: dict[str, RemoteCommandResult] = {}
        self.raise_on: str | None = None
        self.remote_log = ""
        self.studio_version = Version.parse("2.8.2")
        self.studio_read_error: Exception | None = None
        self.studio_read_calls = 0

    def read_studio_version(self) -> Version:
        self.studio_read_calls += 1
        if self.studio_read_error is not None:
            raise self.studio_read_error
        return self.studio_version

    def upload_file(self, local_path: Path, remote_path: str, *, timeout_s: float) -> None:
        del timeout_s
        if self.fail_upload:
            raise TransferError("upload failed", stage="transfer")
        self.uploads.append((Path(local_path), remote_path))
        self.uploaded_bytes[remote_path] = Path(local_path).read_bytes()

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> RemoteCommandResult:
        self.commands.append((command, sudo))
        self.command_timeouts.append((command, timeout_s))
        if self.raise_on and self.raise_on in command:
            raise RemoteCommandError("simulated transport failure", stage="ssh")
        for fragment, result in self.fail_on.items():
            if fragment in command:
                return result
        if command.startswith(f"test -f {REMOTE_START_SCRIPT}"):
            return RemoteCommandResult(0, "present\n")
        if "nohup sh" in command:
            return RemoteCommandResult(0, "4321\n")
        if command.startswith("tail "):
            return RemoteCommandResult(0, self.remote_log)
        if command.startswith("cat "):
            return RemoteCommandResult(0, self.release_config_text)
        if "wc -c" in command:
            lines = "\n".join(f"{name} {size}" for name, size in self.key_sizes.items())
            return RemoteCommandResult(0, lines)
        return RemoteCommandResult(0)


class FakeCancellation:
    @property
    def is_cancelled(self) -> bool:
        return False

    def raise_if_cancelled(self, stage: str) -> None:
        del stage


def _device_info(
    *,
    architecture: Architecture = Architecture.AARCH64,
) -> DeviceInfo:
    return DeviceInfo(
        ip="192.168.1.76",
        arm_sn="XI130504F56A13",
        arm_model=ArmModel.XI1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=architecture,
        axis_count=6,
        device_type=6,
    )


def _context(tmp_path: Path, **overrides: object) -> UpgradeContext:
    values: dict[str, object] = {
        "device": _device_info(),
        "versions": DeviceVersions(studio=Version.parse("2.0.2")),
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


def _inner_tar(sizes: dict[str, int]) -> bytes:
    """构造内层 tar；每个成员的 size 与写入内容严格一致。"""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, size in sizes.items():
            data = b"x" * size
            info = tarfile.TarInfo(KEY_FILES[name][1])
            info.size = len(data)
            info.mode = 0o755
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _x86_context(tmp_path: Path, **overrides: object) -> UpgradeContext:
    return _context(
        tmp_path,
        device=_device_info(architecture=Architecture.X86_64),
        **overrides,
    )


def _package(tmp_path: Path, *, version: str = "2.8.2", arch: str = "aarch64") -> Package:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as outer:
        version_data = (version + "\n").encode()
        info = tarfile.TarInfo("linux/version.txt")
        info.size = len(version_data)
        outer.addfile(info, io.BytesIO(version_data))
        payload = _inner_tar(KEY_SIZES)
        inner = tarfile.TarInfo("linux/xarm.tar.gz")
        inner.size = len(payload)
        outer.addfile(inner, io.BytesIO(payload))
    path = tmp_path / f"xarmstudio-{arch}-{version}.tar.gz"
    path.write_bytes(buffer.getvalue())
    return Package(item=UpgradeItemType.STUDIO, version=Version.parse(version), path=path)


def _step_names(report: object) -> list[str]:
    return [step.name for step in report.steps]  # type: ignore[attr-defined]


def test_install_happy_path_restarts_verifies_and_cleans_backup(tmp_path: Path) -> None:
    """成功路径：立即重启服务校验目标版本并清理 software-bak。"""
    device = FakeDevice()
    reporter = RecordingProgressReporter()
    report = StudioInstaller(reporter=reporter).install(
        device, _context(tmp_path), _package(tmp_path)
    )

    assert report.error_code is None
    assert report.requires_reboot_verification is True
    assert not any(REMOTE_BACKUP_DIR in warning for warning in report.warnings)
    assert "cleanup_backup" in _step_names(report)
    assert _step_names(report) == [
        "inspect_package",
        "stop_studio",
        "upload_package",
        "backup_software",
        "upload_script",
        "run_install",
        "verify_key_files",
        "write_release_config",
        "restart_studio",
        "verify_studio_version",
        "cleanup_backup",
    ]
    assert device.studio_read_calls == 1
    commands = [command for command, _ in device.commands]
    backup_rm_index = commands.index(f"rm -rf {REMOTE_BACKUP_DIR}")
    backup_move_index = commands.index(f"mv {REMOTE_SOFTWARE_DIR} {REMOTE_BACKUP_DIR}")
    cleanup_rm_index = commands.index(f"rm -rf {REMOTE_BACKUP_DIR}", backup_rm_index + 1)
    assert backup_rm_index < backup_move_index < cleanup_rm_index
    assert commands.count(f"rm -rf {REMOTE_BACKUP_DIR}") == 2
    assert not any("/tmp/linux" in command for command in commands)
    assert any("cleaning Studio upgrade residual" in message for message in reporter.messages())


def test_install_script_uses_dedicated_timeout(tmp_path: Path) -> None:
    """安装脚本在 SD 卡上耗时超过通用 60s，必须使用独立超时。"""
    device = FakeDevice()

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.error_code is None
    install_timeouts = [
        timeout
        for command, timeout in device.command_timeouts
        if command.startswith(f"{REMOTE_SCRIPT_PATH} ")
    ]
    assert install_timeouts == [STUDIO_INSTALL_TIMEOUT_S]
    assert STUDIO_INSTALL_TIMEOUT_S > 60.0


def test_install_stops_through_injected_studio_service(tmp_path: Path) -> None:
    """安装事务通过注入的 StudioService 停止并重启服务。"""

    class FakeService:
        def __init__(self) -> None:
            self.calls: list[tuple[object, float]] = []
            self.restart_calls: list[tuple[object, float, Version | None]] = []

        def stop(self, device: object, *, command_timeout_s: float) -> object:
            from xarm_upgrader.upgrades.studio import StudioStopResult

            self.calls.append((device, command_timeout_s))
            return StudioStopResult()

        def restart(
            self,
            device: object,
            *,
            command_timeout_s: float,
            studio_version_reader: object,
            expected_version: Version | None = None,
        ) -> StudioRestartResult:
            del studio_version_reader
            self.restart_calls.append((device, command_timeout_s, expected_version))
            return StudioRestartResult(
                steps=(
                    InstallStep(name="check_start_script"),
                    InstallStep(name="stop_studio"),
                    InstallStep(name="start_studio", message="pid=4321"),
                    InstallStep(name="wait_studio", message="2.8.2"),
                    InstallStep(name="verify_studio_version", message="2.8.2"),
                ),
                version_after=Version.parse("2.8.2"),
                expected_version=expected_version,
                start_pid="4321",
                stop_message="stopped",
                read_attempts=1,
                waited_s=0.0,
            )

    device = FakeDevice()
    service = FakeService()

    report = StudioInstaller(service=service).install(  # type: ignore[arg-type]
        device,
        _context(tmp_path),
        _package(tmp_path),
    )

    assert report.error_code is None
    assert service.calls == [(device, 60.0)]
    assert service.restart_calls == [(device, 60.0, Version.parse("2.8.2"))]


def test_install_records_remote_log_tail(tmp_path: Path) -> None:
    device = FakeDevice()
    device.remote_log = "start install\nupdate xarmcore"

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.output_tail[-2:] == ("start install", "update xarmcore")
    assert any(command.startswith("tail -n 20") for command, _ in device.commands)


def test_install_uses_validated_metadata_without_reopening_package(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """计划阶段已校验的包不再被安装器第二次扫描。"""
    package = _package(tmp_path)
    inspection = PackageInspection(
        declared_version=Version.parse("2.8.2"),
        key_file_sizes=tuple((name, KEY_SIZES[name]) for name in KEY_FILES),
    )
    package = replace(package, inspection=inspection)

    def fail(_path: Path) -> object:
        raise AssertionError("a validated package must not be reopened")

    monkeypatch.setattr("xarm_upgrader.upgrades.studio.installer.read_package_info", fail)

    report = StudioInstaller().install(FakeDevice(), _context(tmp_path), package)

    assert report.error_code is None


def test_validated_metadata_version_mismatch_is_rejected_before_upload(
    tmp_path: Path,
) -> None:
    package = _package(tmp_path)
    inspection = PackageInspection(
        declared_version=Version.parse("2.9.0"),
        key_file_sizes=tuple((name, KEY_SIZES[name]) for name in KEY_FILES),
    )
    device = FakeDevice()

    report = StudioInstaller().install(
        device,
        _context(tmp_path),
        replace(package, inspection=inspection),
    )

    assert report.failure_step == "check_package"
    assert report.error_code is ErrorCode.STUDIO_INSTALL_FAILED
    assert device.uploads == []


def test_rollback_uses_three_separate_commands(tmp_path: Path) -> None:
    """回归：回滚必须是三条独立命令，不能因缺逗号拼成一条。"""
    device = FakeDevice()
    device.fail_on[INSTALL_FAILURE_FRAGMENT] = RemoteCommandResult(1, stderr="boom")

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    rollback_commands = [c for c, _ in device.commands if c.split()[0] in {"rm", "mv", "chown"}]
    # 回滚后还有 finally 中的清理（rm -f 脚本/包），因此按内容定位，而不是取末尾三条。
    rm_index = rollback_commands.index(f"rm -rf {REMOTE_SOFTWARE_DIR}")
    tail = rollback_commands[rm_index : rm_index + 3]
    assert tail[0] == f"rm -rf {REMOTE_SOFTWARE_DIR}"
    assert tail[1] == f"mv {REMOTE_BACKUP_DIR} {REMOTE_SOFTWARE_DIR}"
    assert tail[2] == f"chown -R uf:uf {REMOTE_SOFTWARE_DIR}"
    for command in tail:
        assert command.count("sudo") == 0
        assert command.count(" mv ") <= 1
    assert report.error_code is ErrorCode.REMOTE_COMMAND_FAILED
    assert report.failure_step == "run_install"


def test_install_failure_records_remote_log_tail(tmp_path: Path) -> None:
    device = FakeDevice()
    device.fail_on[INSTALL_FAILURE_FRAGMENT] = RemoteCommandResult(1, stderr="boom")
    device.remote_log = "start install\nxarmcore is not in package or is null"

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.failure_step == "run_install"
    assert "xarmcore is not in package or is null" in report.output_tail


def test_backup_failure_aborts_before_install(tmp_path: Path) -> None:
    """备份失败必须中止，不能继续覆盖现场。"""
    device = FakeDevice()
    device.fail_on[f"mv {REMOTE_SOFTWARE_DIR}"] = RemoteCommandResult(1, stderr="mv failed")

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.failure_step == "backup_software"
    assert not any(c.startswith(REMOTE_SCRIPT_PATH) for c, _ in device.commands)
    # 失败后仍执行回滚
    assert _step_names(report)[-1] == "rollback"


def test_backup_follows_old_production_command_order(tmp_path: Path) -> None:
    """备份固定按旧生产工具顺序执行：chown → rm -rf software-bak → mv。"""
    device = FakeDevice()

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.error_code is None
    assert report.requires_reboot_verification is True
    assert device.uploads
    commands = [command for command, _ in device.commands]
    chown_index = commands.index(f"chown -R uf:uf {REMOTE_SOFTWARE_DIR}")
    remove_index = commands.index(f"rm -rf {REMOTE_BACKUP_DIR}")
    move_index = commands.index(f"mv {REMOTE_SOFTWARE_DIR} {REMOTE_BACKUP_DIR}")
    assert chown_index < remove_index < move_index
    assert commands[remove_index - 1] == f"chown -R uf:uf {REMOTE_SOFTWARE_DIR}"
    assert commands[move_index - 1] == f"rm -rf {REMOTE_BACKUP_DIR}"


def test_backup_removal_failure_aborts_before_moving_software(
    tmp_path: Path,
) -> None:
    """删除旧备份失败时不得继续移动软件目录，也不得触发回滚。"""
    device = FakeDevice()
    device.fail_on[f"rm -rf {REMOTE_BACKUP_DIR}"] = RemoteCommandResult(1, stderr="rm stale failed")

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.failure_step == "backup_software"
    assert report.error_code is ErrorCode.REMOTE_COMMAND_FAILED
    assert report.reason is not None and "(step: rm)" in report.reason
    commands = [command for command, _ in device.commands]
    assert f"mv {REMOTE_SOFTWARE_DIR} {REMOTE_BACKUP_DIR}" not in commands
    assert not any(c.startswith(REMOTE_SCRIPT_PATH) for c in commands)
    assert not any(c == f"rm -rf {REMOTE_SOFTWARE_DIR}" for c in commands)


def test_size_mismatch_triggers_rollback(tmp_path: Path) -> None:
    """关键文件大小与包内不一致时必须回滚。"""
    device = FakeDevice()
    device.key_sizes["xarmcore/xarmcore"] = 1

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.failure_step == "verify_key_files"
    assert report.error_code is ErrorCode.RESOURCE_INVALID
    assert _step_names(report)[-1] == "rollback"
    assert any(f"mv {REMOTE_BACKUP_DIR}" in c for c, _ in device.commands)


def test_missing_key_file_triggers_rollback(tmp_path: Path) -> None:
    device = FakeDevice()
    del device.key_sizes["xarmjedi/xarm_jedi.py"]
    device.fail_on["wc -c"] = RemoteCommandResult(3, stdout="missing:xarmjedi/xarm_jedi.py")

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.failure_step == "verify_key_files"
    assert _step_names(report)[-1] == "rollback"


def test_rollback_failure_is_reported_distinctly(tmp_path: Path) -> None:
    """回滚自身失败必须用独立错误码标记，提示设备可能处于半安装状态。"""
    device = FakeDevice()
    device.fail_on[INSTALL_FAILURE_FRAGMENT] = RemoteCommandResult(1, stderr="boom")
    device.fail_on[f"mv {REMOTE_BACKUP_DIR}"] = RemoteCommandResult(1, stderr="rollback failed")

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.error_code is ErrorCode.STUDIO_ROLLBACK_FAILED
    assert "half-installed" in (report.reason or "")


def test_failure_before_backup_does_not_rollback(tmp_path: Path) -> None:
    """备份建立前失败时绝不能回滚。

    此时 ``software`` 仍在原处，回滚的 ``rm -rf software`` 会删掉现场正在使用
    的目录，把一次普通失败升级为设备不可用。
    """
    device = FakeDevice()
    device.fail_upload = True

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.failure_step == "transfer"
    rollback = next(s for s in report.steps if s.name == "rollback")
    assert rollback.succeeded is True
    assert "skipped" in (rollback.message or "")
    assert not any(c == f"rm -rf {REMOTE_SOFTWARE_DIR}" for c, _ in device.commands)
    assert not any(f"mv {REMOTE_BACKUP_DIR}" in c for c, _ in device.commands)


def test_stop_failure_does_not_rollback(tmp_path: Path) -> None:
    """停进程阶段失败同样在备份之前，不得回滚。"""
    device = FakeDevice()
    device.raise_on = "ps -aux | awk"

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    # 停进程命令不把异常当失败（进程不存在属正常），流程应继续到安装。
    assert report.error_code is None
    assert any(name == "run_install" for name in _step_names(report))


def test_release_config_is_written_back(tmp_path: Path) -> None:
    """安装成功必须把 version 写回 release_config.json。"""
    device = FakeDevice()
    StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    config_uploads = [remote for _, remote in device.uploads if remote == REMOTE_RELEASE_CONFIG]
    assert config_uploads == [REMOTE_RELEASE_CONFIG]
    payload = json.loads(device.uploaded_bytes[REMOTE_RELEASE_CONFIG].decode("utf-8"))
    assert payload["version"] == "2.8.2"
    assert payload["xArmStudio"]["version"] == "2.0.2"


def test_malformed_release_config_is_left_untouched(tmp_path: Path) -> None:
    """现场文件 JSON 损坏时不得覆盖，只记录失败步骤与 warning。"""
    device = FakeDevice()
    device.release_config_text = '{"a": 1 "b": 2}'

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.error_code is None
    step = next(s for s in report.steps if s.name == "write_release_config")
    assert step.succeeded is False
    assert "not valid JSON" in (step.message or "")
    assert not any(remote == REMOTE_RELEASE_CONFIG for _, remote in device.uploads)
    assert any("release_config.json was not updated" in w for w in report.warnings)


def test_release_config_written_from_pre_install_baseline(tmp_path: Path) -> None:
    """安装脚本会用包内损坏的 config 覆盖现场；写回必须用安装前留存的基线。

    否则安装后 ``cat`` 读到的是损坏文件，写回会静默跳过，复检拿不到目标版本。
    """
    device = FakeDevice()
    cat_calls = {"count": 0}

    original = device.execute_command

    def execute_command(command, *, timeout_s, sudo=False):  # type: ignore[no-untyped-def]
        if command.startswith("cat "):
            cat_calls["count"] += 1
            if cat_calls["count"] > 1:
                # 安装后现场已被包内的损坏 config 覆盖
                return RemoteCommandResult(0, '{"broken": 1 "x": 2}')
        return original(command, timeout_s=timeout_s, sudo=sudo)

    device.execute_command = execute_command  # type: ignore[method-assign]

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert report.error_code is None
    payload = json.loads(device.uploaded_bytes[REMOTE_RELEASE_CONFIG].decode("utf-8"))
    assert payload["version"] == "2.8.2"
    assert payload["xArmStudio"]["version"] == "2.0.2"


def test_no_rollback_when_backup_never_created(tmp_path: Path) -> None:
    """``software`` 未被移走时，失败绝不能触发 ``rm -rf software``。"""
    device = FakeDevice()
    device.fail_on[f"mv {REMOTE_SOFTWARE_DIR}"] = RemoteCommandResult(1, stderr="mv failed")

    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert not any(c == f"rm -rf {REMOTE_SOFTWARE_DIR}" for c, _ in device.commands)
    rollback = next(s for s in report.steps if s.name == "rollback")
    assert "skipped" in (rollback.message or "")


def test_install_script_is_verbatim_production_copy() -> None:
    """安装脚本必须与生产工具逐字一致。"""
    assert INSTALL_SCRIPT.startswith("#!/bin/bash\nfunction install() {")
    assert "tar -xhf /tmp/linux/xarm.tar.gz -C /tmp/linux" in INSTALL_SCRIPT
    assert 'if [ "$ele" = "config" ]' in INSTALL_SCRIPT
    assert "python is not in package or is null" in INSTALL_SCRIPT


def test_install_never_uses_echo_to_write_script(tmp_path: Path) -> None:
    """回归：不得用 echo '<脚本>' > file 写脚本。"""
    device = FakeDevice()
    StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert not any("echo '" in command for command, _ in device.commands)
    assert any(remote == REMOTE_SCRIPT_PATH for _, remote in device.uploads)


def test_version_mismatch_between_name_and_inner_tar(tmp_path: Path) -> None:
    """包内版本与计划版本不一致时拒绝安装。"""
    device = FakeDevice()
    package = _package(tmp_path, version="2.8.2")
    wrong = Package(
        item=UpgradeItemType.STUDIO,
        version=Version.parse("2.9.0"),
        path=package.path,
    )

    report = StudioInstaller().install(device, _context(tmp_path), wrong)

    assert report.failure_step == "check_package"
    assert report.error_code is ErrorCode.STUDIO_INSTALL_FAILED
    assert device.uploads == []


def test_corrupt_package_is_rejected_before_upload(tmp_path: Path) -> None:
    device = FakeDevice()
    bad = Package(
        item=UpgradeItemType.STUDIO,
        version=Version.parse("2.8.2"),
        path=tmp_path / "xarmstudio-aarch64-2.8.2.tar.gz",
    )
    bad.path.write_bytes(b"not a tar")

    report = StudioInstaller().install(device, _context(tmp_path), bad)

    assert report.failure_step == "inspect_package"
    assert device.uploads == []


def test_dry_run_does_not_touch_device(tmp_path: Path) -> None:
    device = FakeDevice()
    report = StudioInstaller().install(
        device,
        _context(tmp_path, dry_run=True),
        _package(tmp_path),
    )

    assert device.uploads == []
    assert device.commands == []
    assert report.requires_reboot_verification is False
    assert any("dry run" in warning for warning in report.warnings)


def test_cleanup_removes_script_and_package_on_success(tmp_path: Path) -> None:
    device = FakeDevice()
    StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    commands = [c for c, _ in device.commands]
    assert f"rm -f {REMOTE_SCRIPT_PATH}" in commands
    assert any(c.startswith("rm -f /home/uf/.UFACTORY/xarmstudio") for c in commands)


def test_after_verification_is_an_explicit_idempotent_fallback(tmp_path: Path) -> None:
    """备份清理可在安装后立即执行；after_verification 仍可显式重试。"""
    device = FakeDevice()
    installer = StudioInstaller()
    installer.install(device, _context(tmp_path), _package(tmp_path))
    before = len(device.commands)

    steps = installer.after_verification(device, _context(tmp_path))

    assert len(steps) == 1
    assert steps[0].succeeded is True
    assert len(device.commands) == before + 1
    assert device.commands[-1][0] == f"rm -rf {REMOTE_BACKUP_DIR}"
    assert device.commands[-1][1] is True


def test_version_mismatch_stops_flow_and_keeps_backup(tmp_path: Path) -> None:
    """重启后版本不是目标版本：失败报告、保留备份、不清理。"""
    device = FakeDevice()
    device.studio_version = Version.parse("2.8.1")
    reporter = RecordingProgressReporter()

    report = StudioInstaller(reporter=reporter).install(
        device, _context(tmp_path), _package(tmp_path)
    )

    assert report.failure_step == "verify_studio_version"
    assert report.error_code is ErrorCode.STUDIO_UPDATE_VERIFICATION_FAILED
    assert report.reason is not None
    assert "2.8.1" in report.reason and "2.8.2" in report.reason
    assert report.requires_reboot_verification is False
    assert sum(command == f"rm -rf {REMOTE_BACKUP_DIR}" for command, _ in device.commands) == 1, (
        "备份前删除旧备份后，版本校验失败不得再清理本轮备份"
    )
    verify = next(step for step in report.steps if step.name == "verify_studio_version")
    assert verify.succeeded is False
    assert verify.error_code is ErrorCode.STUDIO_UPDATE_VERIFICATION_FAILED
    warnings = reporter.messages(level="warning")
    assert any(
        "Studio update version verification failed" in message and "2.8.1" in message
        for message in warnings
    )


def test_restart_start_failure_is_logged_and_flow_continues(tmp_path: Path) -> None:
    """启动失败：只记 warning、保留备份并继续后续流程。"""
    device = FakeDevice()
    device.fail_on["nohup sh"] = RemoteCommandResult(3, stderr="start failed")
    reporter = RecordingProgressReporter()

    report = StudioInstaller(reporter=reporter).install(
        device, _context(tmp_path), _package(tmp_path)
    )

    assert report.error_code is None
    assert report.failure_step is None
    assert report.requires_reboot_verification is True
    assert sum(command == f"rm -rf {REMOTE_BACKUP_DIR}" for command, _ in device.commands) == 1
    restart = next(step for step in report.steps if step.name == "restart_studio")
    assert restart.succeeded is False
    assert restart.error_code is ErrorCode.STUDIO_START_COMMAND_FAILED
    assert "cleanup_backup" not in _step_names(report)
    assert any(
        REMOTE_BACKUP_DIR in warning and "kept until" in warning for warning in report.warnings
    )
    warnings = reporter.messages(level="warning")
    assert any(
        "continuing without cleaning the backup" in message
        and "STUDIO_START_COMMAND_FAILED" in message
        for message in warnings
    )


def test_restart_timeout_is_logged_and_flow_continues(tmp_path: Path) -> None:
    """服务启动后读不到版本：按启动失败处理，warning 后继续。"""
    device = FakeDevice()
    device.studio_read_error = DeviceReadError("still starting", stage="versions")
    clock = _FakeClock()
    service = StudioService(
        clock=clock,
        sleep=clock.sleep,
        restart_timeout_s=1.0,
        restart_poll_s=0.5,
    )
    reporter = RecordingProgressReporter()

    report = StudioInstaller(service=service, reporter=reporter).install(
        device, _context(tmp_path), _package(tmp_path)
    )

    assert report.error_code is None
    assert report.failure_step is None
    assert "cleanup_backup" not in _step_names(report)
    restart = next(step for step in report.steps if step.name == "restart_studio")
    assert restart.succeeded is False
    assert restart.error_code is ErrorCode.STUDIO_NOT_READY
    assert sum(command == f"rm -rf {REMOTE_BACKUP_DIR}" for command, _ in device.commands) == 1
    warnings = reporter.messages(level="warning")
    assert any(
        "continuing without cleaning the backup" in message and "STUDIO_NOT_READY" in message
        for message in warnings
    )


def test_backup_cleanup_failure_is_warning_and_flow_continues(tmp_path: Path) -> None:
    """版本校验成功后清理失败：只记 warning 与失败步骤，不判模块失败。"""
    device = FakeDevice()
    original = device.execute_command
    rm_calls = 0

    def execute_command(command: str, **kwargs: object) -> RemoteCommandResult:
        nonlocal rm_calls
        if command == f"rm -rf {REMOTE_BACKUP_DIR}":
            rm_calls += 1
            if rm_calls == 2:
                device.commands.append((command, bool(kwargs.get("sudo", False))))
                return RemoteCommandResult(1, stderr="rm denied")
        return original(command, **kwargs)  # type: ignore[arg-type]

    device.execute_command = execute_command  # type: ignore[method-assign]
    reporter = RecordingProgressReporter()

    report = StudioInstaller(reporter=reporter).install(
        device, _context(tmp_path), _package(tmp_path)
    )

    assert report.error_code is None
    assert report.failure_step is None
    cleanup = next(step for step in report.steps if step.name == "cleanup_backup")
    assert cleanup.succeeded is False
    assert cleanup.error_code is ErrorCode.STUDIO_CLEANUP_FAILED
    assert any("Studio backup cleanup failed" in warning for warning in report.warnings)
    warnings = reporter.messages(level="warning")
    assert any(
        "Studio backup cleanup failed" in message and "STUDIO_CLEANUP_FAILED" in message
        for message in warnings
    )


class _FakeClock:
    """虚拟时钟，避免重启轮询测试真实等待。"""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_verify_command_uses_wc_not_stat(tmp_path: Path) -> None:
    """校验必须用 POSIX 可用的 wc -c，不依赖 GNU stat。"""
    device = FakeDevice()
    StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    verify = next(c for c, _ in device.commands if "wc -c" in c)
    assert "stat -c" not in verify
    assert "exit 3" in verify


@pytest.mark.parametrize("relative", ["python/bin/python", "xarmjedi/xarm_jedi.py"])
def test_verify_parses_all_four_key_files(tmp_path: Path, relative: str) -> None:
    device = FakeDevice()
    StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    verify = next(c for c, _ in device.commands if "wc -c" in c)
    assert relative in verify


# ---------------------------------------------------------------------------
# x86_64 守护启动脚本
# ---------------------------------------------------------------------------


def test_x86_install_rewrites_xarmdaemon_start_script(tmp_path: Path) -> None:
    device = FakeDevice()
    report = StudioInstaller().install(
        device,
        _x86_context(tmp_path),
        _package(tmp_path, arch="x86_64"),
    )

    assert report.error_code is None
    assert _step_names(report) == [
        "inspect_package",
        "stop_studio",
        "upload_package",
        "backup_software",
        "upload_script",
        "run_install",
        "verify_key_files",
        "write_release_config",
        "rewrite_init_script",
        "restart_studio",
        "verify_studio_version",
        "cleanup_backup",
    ]
    assert REMOTE_X86_DAEMON_TMP in device.uploaded_bytes
    assert device.uploaded_bytes[REMOTE_X86_DAEMON_TMP] == X86_DAEMON_START_SCRIPT.encode()
    assert b"\r\n" not in device.uploaded_bytes[REMOTE_X86_DAEMON_TMP]
    commands = {command: sudo for command, sudo in device.commands}
    for expected in (
        f"mv {REMOTE_X86_DAEMON_TMP} {REMOTE_X86_DAEMON_SCRIPT}",
        f"chown root:root {REMOTE_X86_DAEMON_SCRIPT}",
        f"chmod 0744 {REMOTE_X86_DAEMON_SCRIPT}",
    ):
        assert expected in commands
        assert commands[expected] is True


def test_aarch64_install_does_not_rewrite_daemon_script(tmp_path: Path) -> None:
    device = FakeDevice()
    report = StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert "rewrite_init_script" not in _step_names(report)
    assert REMOTE_X86_DAEMON_TMP not in device.uploaded_bytes
    assert not any("/etc/local.d/" in command for command, _ in device.commands)


def test_x86_daemon_rewrite_failure_triggers_rollback(tmp_path: Path) -> None:
    device = FakeDevice()
    device.fail_on[f"mv {REMOTE_X86_DAEMON_TMP}"] = RemoteCommandResult(1, stderr="mv failed")

    report = StudioInstaller().install(
        device,
        _x86_context(tmp_path),
        _package(tmp_path, arch="x86_64"),
    )

    assert report.failure_step == "rewrite_init_script"
    assert report.error_code is ErrorCode.REMOTE_COMMAND_FAILED
    rollback = next(step for step in report.steps if step.name == "rollback")
    assert rollback.succeeded is True
    commands = [command for command, _ in device.commands]
    assert f"rm -rf {REMOTE_SOFTWARE_DIR}" in commands
    assert f"mv {REMOTE_BACKUP_DIR} {REMOTE_SOFTWARE_DIR}" in commands
    assert f"rm -f {REMOTE_X86_DAEMON_TMP}" in commands


def test_after_verification_failure_carries_stable_error_code() -> None:
    device = FakeDevice()
    device.fail_on[f"rm -rf {REMOTE_BACKUP_DIR}"] = RemoteCommandResult(1, stderr="rm denied")

    steps = StudioInstaller().after_verification(device, _context(Path(".")))

    assert len(steps) == 1
    assert steps[0].succeeded is False
    assert steps[0].error_code is ErrorCode.STUDIO_CLEANUP_FAILED
    assert steps[0].message == "rm denied"


def test_release_config_read_transport_error_returns_failure_report(tmp_path: Path) -> None:
    """安装前读取基线时传输异常也必须落成报告并保留已有步骤。"""
    device = FakeDevice()
    device.raise_on = "cat "
    package = replace(_package(tmp_path), sha256="a" * 64)
    context = _context(tmp_path)

    report = StudioInstaller().install(device, context, package)

    assert report.failure_step == "read_release_config"
    assert report.error_code is ErrorCode.REMOTE_COMMAND_FAILED
    assert report.package_sha256 == "a" * 64
    assert report.version_before == context.versions.studio
    assert _step_names(report) == [
        "inspect_package",
        "read_release_config",
    ]
    failed_step = report.steps[-1]
    assert failed_step.error_code is ErrorCode.REMOTE_COMMAND_FAILED
    assert device.uploads == []
    assert not any(command.startswith("NAME=") for command, _ in device.commands)


def test_early_install_failure_keeps_package_digest_and_version(tmp_path: Path) -> None:
    device = FakeDevice()
    device.fail_on[f"chown -R uf:uf {REMOTE_SOFTWARE_DIR}"] = RemoteCommandResult(
        1, stderr="chown denied"
    )
    package = replace(_package(tmp_path), sha256="b" * 64)
    context = _context(tmp_path)

    report = StudioInstaller().install(device, context, package)

    assert report.failure_step == "backup_software"
    assert report.package_sha256 == "b" * 64
    assert report.version_before == context.versions.studio
    assert _step_names(report) == [
        "inspect_package",
        "stop_studio",
        "upload_package",
        "rollback",
    ]
