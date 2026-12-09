"""H29 控制器磁盘不足（故障注入）。

用途：在真实控制器上验证磁盘空间不足时，固件包上传失败、安装脚本不会
执行，也不会进入任何烧写或重启。

故障注入方式：

* 把固件安装器的远端工作目录临时指向 ``/dev/full``（标准字符设备，任何
  写入都返回内核 ``ENOSPC`` / ``No space left on device``）；
* 使用真实 SSH/SFTP 上传真实固件包，让传输层收到真实的磁盘已满错误；
* **不填满控制器的真实分区**，测试结束后无需删除大文件。

安全边界：

* 远端包名固定为 ``/dev/full``，不会覆盖任何生产文件；
* 安装脚本路径改为测试专用的 ``/home/uf/install_firmware_h29.sh``；
* 先用正常会话校验架构、身份与 ``/dev/full`` 可写，再获取设备锁；
* 安装器失败后不执行 ``chmod``、安装脚本或重启；
* 结束后恢复安装器模块常量、释放设备锁，并复核安装日志未变化、
  ``/dev/full`` 仍是字符设备、测试脚本不存在；
* 必须显式传 ``--allow-disk-full-test``。

用法::

    python scripts/hardware_disk_full.py --ip 192.168.1.76 \
        --allow-disk-full-test
    python scripts/hardware_disk_full.py --ip 192.168.1.76 \
        --allow-disk-full-test --json

退出码：``0`` 上传失败、未安装、未重启且清理完成；``1`` 任一检查失败；
``2`` 参数、配置、依赖或授权错误。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import RemoteCommandError, UpgradeError
from xarm_upgrader.domain.models.device import DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.exit_codes import ExitCode
from xarm_upgrader.upgrades.firmware import installer as installer_module
from xarm_upgrader.upgrades.firmware.installer import FirmwareInstaller

DEFAULT_IP = "192.168.1.76"
DEFAULT_PACKAGE = "packages/firmware/xarmcontroller-aarch64-2.8.2.tar.gz"
DEFAULT_TARGET_VERSION = "2.8.2"

#: 标准 ENOSPC 设备；任何写入都返回磁盘已满，不占用真实空间。
TEST_WORK_DIR = "/dev"
TEST_PACKAGE_NAME = "full"
TEST_PACKAGE_PATH = f"{TEST_WORK_DIR}/{TEST_PACKAGE_NAME}"
TEST_SCRIPT_PATH = "/home/uf/install_firmware_h29.sh"
PRODUCTION_LOG_PATH = "/home/uf/install_firmware.log"
LOCK_PATH = "/run/xarm_upgrade.lock"


@dataclass(frozen=True, slots=True)
class Step:
    """一项探针检查的结果。"""

    name: str
    ok: bool
    detail: Any = None
    error: dict[str, str] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "detail": self.detail,
            "error": self.error,
        }


class RecordingSession:
    """转发设备会话，记录安装器实际执行的上传与命令。

    只允许安装器的清理命令；即使 ENOSPC 没有按预期发生，也绝不允许
    ``chmod`` 或安装脚本被执行。
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.commands: list[str] = []
        self.uploads: list[str] = []
        self.blocked: list[str] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def execute_command(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> Any:
        self.commands.append(command)
        if command != f"rm -f {TEST_SCRIPT_PATH}":
            self.blocked.append(command)
            raise RemoteCommandError(
                f"command blocked by the H29 probe: {command}",
                stage="probe",
            )
        return self._inner.execute_command(command, timeout_s=timeout_s, sudo=sudo)

    def upload_file(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
    ) -> None:
        self.uploads.append(remote_path)
        self._inner.upload_file(local_path, remote_path, timeout_s=timeout_s)


def evaluate_result(
    *,
    failure_step: str | None,
    error_code: str | None,
    step_names: list[str],
    reason: str | None,
    install_log_before: str | None,
    install_log_after: str | None,
    script_present_after: bool,
    dev_full_present: bool,
    enospc_confirmed: bool,
    lock_present_after: bool,
    commands: list[str],
    uploads: list[str],
) -> dict[str, Any]:
    """按 H29 判据评估一次注入结果。"""
    transfer_failed = failure_step is not None and error_code == ErrorCode.TRANSFER_FAILED.value
    install_not_started = not any(
        name in {"upload_package", "upload_script", "run_install"} for name in step_names
    )
    no_reboot = not any("reboot" in command.lower() for command in commands)
    no_flash = not any(
        marker in command.lower()
        for command in commands
        for marker in ("flash", "ymodem", "insmod", "rmmod")
    )
    log_unchanged = install_log_before == install_log_after
    clean = not script_present_after and not lock_present_after
    checks: dict[str, Any] = {
        "transfer_failed": transfer_failed,
        "install_not_started": install_not_started,
        "no_reboot": no_reboot,
        "no_flash_command": no_flash,
        "install_log_unchanged": log_unchanged,
        "dev_full_still_present": dev_full_present,
        "enospc_device_confirmed": enospc_confirmed,
        "cleanup_complete": clean,
        "upload_reached_enospc_target": TEST_PACKAGE_PATH in uploads,
    }
    checks["succeeded"] = all(checks.values())
    return checks


def _step(name: str, action: Any) -> Step:
    try:
        return Step(name, True, detail=action())
    except Exception as exc:
        return Step(name, False, error=_error(exc))


def _error(exc: BaseException) -> dict[str, str]:
    code = getattr(exc, "code", None)
    value = getattr(code, "value", type(exc).__name__)
    return {"code": str(value), "message": str(exc)}


def _run(session: Any, command: str, timeout_s: float, *, sudo: bool = False) -> Any:
    return session.execute_command(command, timeout_s=timeout_s, sudo=sudo)


def _stat(session: Any, path: str, timeout_s: float) -> str:
    result = _run(
        session,
        f"stat -c '%s %Y' {path} 2>/dev/null || echo absent",
        timeout_s,
    )
    return result.stdout.strip()


def _present(session: Any, path: str, timeout_s: float) -> bool:
    result = _run(
        session,
        f"test -e {path} && echo present || echo absent",
        timeout_s,
    )
    return "present" in result.stdout


def _dev_full_writable(session: Any, timeout_s: float) -> bool:
    result = _run(
        session,
        "test -w /dev/full && echo writable || echo not-writable",
        timeout_s,
    )
    return result.stdout.strip() == "writable"


def _is_char_device(session: Any, timeout_s: float) -> bool:
    result = _run(
        session,
        "test -c /dev/full && echo char || echo not-char",
        timeout_s,
    )
    return result.stdout.strip() == "char"


def _dev_full_returns_enospc(session: Any, timeout_s: float) -> bool:
    """确认 ``/dev/full`` 的写入确实返回内核 ENOSPC。"""
    result = _run(
        session,
        "dd if=/dev/zero of=/dev/full bs=1 count=1 2>&1; echo rc=$?",
        timeout_s,
    )
    text = result.stdout
    return "No space left on device" in text and "rc=1" in text


class _NoCancellation:
    """诊断脚本不参与取消；供 ``UpgradeContext`` 使用。"""

    @property
    def is_cancelled(self) -> bool:
        return False

    def raise_if_cancelled(self, stage: str) -> None:
        del stage


def build_context(identity: Any, *, package_path: Path, timeout_s: float) -> UpgradeContext:
    """构造只用于上传失败的升级上下文；不含任何目标版本判断。"""
    return UpgradeContext(
        device=identity,
        versions=DeviceVersions(),
        target_version=Version.parse(DEFAULT_TARGET_VERSION),
        package_root=package_path.parent,
        flash_tool_dir=package_path.parent,
        command_timeout_s=timeout_s,
        transfer_timeout_s=timeout_s,
        flash_retry=0,
        cancellation=_NoCancellation(),
    )


def probe(
    ip: str,
    config: AppConfig,
    *,
    package_path: Path,
    session_factory: Any | None = None,
    installer: Any | None = None,
) -> dict[str, Any]:
    """执行一次 H29 注入并返回可序列化报告。"""
    if not package_path.is_file():
        raise UpgradeError(f"package does not exist: {package_path}", stage="package")

    factory = session_factory or XArmControllerFactory()
    installer = installer or FirmwareInstaller()
    session = factory.open(ip, config=config)
    steps: list[Step] = []
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    report = None
    recorder: RecordingSession | None = None
    lock_acquired = False
    timeout = config.common.command_timeout_s
    originals = (
        installer_module.REMOTE_WORK_DIR,
        installer_module.REMOTE_PACKAGE_NAME,
        installer_module.REMOTE_SCRIPT_PATH,
    )
    try:
        steps.append(_step("connect", lambda: session.connect(config.common.connect_timeout_s)))
        if not steps[-1].ok:
            return _report(ip, config, steps, before, after, None, None)

        architecture = _step("read-architecture", session.read_architecture)
        steps.append(architecture)
        if not architecture.ok or architecture.detail is not Architecture.AARCH64:
            steps.append(Step("architecture-supported", False, detail=architecture.detail))
            return _report(ip, config, steps, before, after, None, None)
        steps.append(Step("architecture-supported", True, detail=Architecture.AARCH64.value))

        identity = _step("read-identity", session.read_identity)
        steps.append(identity)
        if not identity.ok:
            return _report(ip, config, steps, before, after, None, None)

        before = {
            "install_log": _stat(session, PRODUCTION_LOG_PATH, timeout),
            "script_present": _present(session, TEST_SCRIPT_PATH, timeout),
            "dev_full_writable": _dev_full_writable(session, timeout),
            "dev_full_is_char": _is_char_device(session, timeout),
            "dev_full_enospc": _dev_full_returns_enospc(session, timeout),
            "lock_present": _present(session, LOCK_PATH, timeout),
        }
        steps.append(
            Step(
                "precheck",
                bool(
                    before["dev_full_writable"]
                    and before["dev_full_is_char"]
                    and before["dev_full_enospc"]
                    and not before["script_present"]
                    and not before["lock_present"]
                ),
                detail=before,
            )
        )
        if not steps[-1].ok:
            return _report(ip, config, steps, before, after, None, None)

        session.acquire_upgrade_lock()
        lock_acquired = True
        steps.append(Step("acquire-lock", True))

        installer_module.REMOTE_WORK_DIR = TEST_WORK_DIR
        installer_module.REMOTE_PACKAGE_NAME = TEST_PACKAGE_NAME
        installer_module.REMOTE_SCRIPT_PATH = TEST_SCRIPT_PATH

        recorder = RecordingSession(session)
        context = build_context(identity.detail, package_path=package_path, timeout_s=timeout)
        package = Package(
            item=UpgradeItemType.FIRMWARE,
            version=Version.parse(DEFAULT_TARGET_VERSION),
            path=package_path,
        )
        report = installer.install(recorder, context, package)
        steps.append(
            Step(
                "installer-returned",
                True,
                detail={
                    "failure_step": report.failure_step,
                    "error_code": None if report.error_code is None else report.error_code.value,
                    "reason": report.reason,
                    "steps": [step.name for step in report.steps],
                },
            )
        )
    except Exception as exc:  # 诊断脚本：意外必须落成失败项
        steps.append(Step("probe", False, error=_error(exc)))
    finally:
        installer_module.REMOTE_WORK_DIR = originals[0]
        installer_module.REMOTE_PACKAGE_NAME = originals[1]
        installer_module.REMOTE_SCRIPT_PATH = originals[2]
        try:
            after = {
                "install_log": _stat(session, PRODUCTION_LOG_PATH, timeout),
                "script_present": _present(session, TEST_SCRIPT_PATH, timeout),
                "dev_full_is_char": _is_char_device(session, timeout),
            }
        except Exception as exc:
            steps.append(Step("postcheck", False, error=_error(exc)))
        if lock_acquired:
            try:
                session.release_upgrade_lock()
                steps.append(Step("release-lock", True))
            except Exception as exc:
                steps.append(Step("release-lock", False, error=_error(exc)))
        try:
            after["lock_present"] = _present(session, LOCK_PATH, timeout)
        except Exception as exc:
            steps.append(Step("postcheck-lock", False, error=_error(exc)))
        try:
            session.close()
            steps.append(Step("close", True))
        except Exception as exc:
            steps.append(Step("close", False, error=_error(exc)))

    return _report(ip, config, steps, before, after, report, recorder)


def _report(
    ip: str,
    config: AppConfig,
    steps: list[Step],
    before: dict[str, Any],
    after: dict[str, Any],
    report: Any | None,
    recorder: RecordingSession | None,
) -> dict[str, Any]:
    step_names = [] if report is None else [step.name for step in report.steps]
    checks = evaluate_result(
        failure_step=None if report is None else report.failure_step,
        error_code=(
            None if report is None or report.error_code is None else report.error_code.value
        ),
        step_names=step_names,
        reason=None if report is None else report.reason,
        install_log_before=before.get("install_log"),
        install_log_after=after.get("install_log"),
        script_present_after=bool(after.get("script_present", True)),
        dev_full_present=bool(after.get("dev_full_is_char", False)),
        enospc_confirmed=bool(before.get("dev_full_enospc", False)),
        lock_present_after=bool(after.get("lock_present", True)),
        commands=[] if recorder is None else recorder.commands,
        uploads=[] if recorder is None else recorder.uploads,
    )
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "target": TEST_PACKAGE_PATH,
        "before": before,
        "after": after,
        "install_report": None
        if report is None
        else {
            "failure_step": report.failure_step,
            "error_code": None if report.error_code is None else report.error_code.value,
            "reason": report.reason,
            "steps": step_names,
        },
        "commands": [] if recorder is None else recorder.commands,
        "blocked_commands": [] if recorder is None else recorder.blocked,
        "uploads": [] if recorder is None else recorder.uploads,
        "checks": checks,
        "writes_performed": ["upgrade lock file", "installer cleanup"],
        "steps": [step.as_dict() for step in steps],
    }


def exit_code(report: dict[str, Any]) -> int:
    """全部检查通过返回 0；依赖/导入错误返回 2；否则返回 1。"""
    for step in report["steps"]:
        error = step.get("error")
        if error is not None and error["code"] in {"ModuleNotFoundError", "ImportError"}:
            return int(ExitCode.CONFIGURATION_ERROR)
    okay = bool(report["checks"].get("succeeded")) and all(step["ok"] for step in report["steps"])
    return int(ExitCode.SUCCESS) if okay else int(ExitCode.FAILURE)


def _print_human(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"H29 控制器磁盘不足注入：{report['ip']} -> {report['target']}")
    print("=" * 72)
    for step in report["steps"]:
        marker = "OK  " if step["ok"] else "FAIL"
        print(f"[{marker}] {step['name']}")
        if step["error"]:
            print(f"        [{step['error']['code']}] {step['error']['message']}")
        elif step["name"] == "precheck":
            print(f"        {json.dumps(step['detail'], ensure_ascii=False, default=str)}")
    if report["install_report"]:
        print("-" * 72)
        print(f"安装结果：{json.dumps(report['install_report'], ensure_ascii=False)}")
    print("-" * 72)
    for name, ok in report["checks"].items():
        print(f"[{'OK  ' if ok else 'FAIL'}] {name}")
    print("未填满真实分区；未执行安装脚本、烧写或重启。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="H29 控制器磁盘不足；通过 /dev/full 触发真实 ENOSPC，不填满分区。",
    )
    parser.add_argument("--ip", default=DEFAULT_IP, help=f"控制器 IP（默认 {DEFAULT_IP}）")
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help=f"配置文件（默认 {DEFAULT_CONFIG_PATH}）",
    )
    parser.add_argument(
        "--package",
        default=DEFAULT_PACKAGE,
        help=f"本地固件包（默认 {DEFAULT_PACKAGE}）",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    parser.add_argument(
        "--allow-disk-full-test",
        action="store_true",
        help="确认允许在真实设备上注入磁盘已满；缺少时拒绝执行",
    )
    args = parser.parse_args(argv)

    if not args.allow_disk_full_test:
        print(
            "error: refusing to inject a disk-full failure without --allow-disk-full-test",
            file=sys.stderr,
        )
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        config = load_config(args.config)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        report = probe(args.ip, config, package_path=Path(args.package))
    except ModuleNotFoundError as exc:
        print(f"error: 缺少依赖（例如 paramiko 或 xarm SDK）: {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        _print_human(report)
    return exit_code(report)


if __name__ == "__main__":
    raise SystemExit(main())
