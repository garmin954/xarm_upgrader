"""H26 上传中网络中断（故障注入）。

用途：在真实控制器上模拟固件包上传过程中断，验证：

* 传输失败被识别为 ``TRANSFER_FAILED``；
* 不执行安装脚本；
* 不重启控制器。

故障注入方式：

* 使用真实 SSH/SFTP 连接，包装 ``ParamikoSshTransport``；
* 在 ``sftp.put`` 的进度回调达到指定比例时抛错并关闭底层连接，模拟
  上传中网络中断；
* 安装器必须在中断后停止，不执行 ``chmod`` 或安装脚本。

安全边界：

* 只使用测试专用远端文件名（``tmp-h26-upload-interrupt`` 与
  ``install_firmware_h26.sh``），通过模块常量覆盖实现；
* 注入前检查测试路径不存在，避免覆盖生产临时文件；
* 注入后所有命令被 ``InterruptingTransport`` 阻断，安装脚本不可能执行；
* 正常情况下不获取锁；实际运行会先由正常会话获取设备锁，最后释放；
* 结束后用正常会话删除测试专用残包与脚本；不删除安装日志；
* 必须显式传 ``--allow-interrupt-test``。

用法::

    python scripts/hardware_upload_interrupt.py --ip 192.168.1.76 \
        --allow-interrupt-test
    python scripts/hardware_upload_interrupt.py --ip 192.168.1.76 \
        --allow-interrupt-test --json

退出码：``0`` 中断、失败判定、未安装、未重启全部符合预期；``1`` 任一
检查失败；``2`` 参数、配置、依赖或授权错误。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import (
    RemoteCommandError,
    TransferError,
    UpgradeError,
)
from xarm_upgrader.domain.models.device import DeviceVersions
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import UpgradeContext
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.exit_codes import ExitCode
from xarm_upgrader.infrastructure.ssh.paramiko_transport import ParamikoSshTransport
from xarm_upgrader.upgrades.firmware import installer as installer_module
from xarm_upgrader.upgrades.firmware.installer import (
    REMOTE_LOG_PATH,
    REMOTE_WORK_DIR,
    FirmwareInstaller,
)

DEFAULT_IP = "192.168.1.76"
DEFAULT_PACKAGE = "packages/firmware/xarmcontroller-aarch64-2.8.2.tar.gz"
DEFAULT_TARGET_VERSION = "2.8.2"
DEFAULT_ABORT_FRACTION = 0.25

#: 测试专用远端名；绝不能与生产临时文件同名。
TEST_PACKAGE_NAME = "tmp-h26-upload-interrupt"
TEST_PACKAGE_PATH = f"{REMOTE_WORK_DIR}/{TEST_PACKAGE_NAME}"
TEST_SCRIPT_PATH = "/home/uf/install_firmware_h26.sh"

#: 注入前允许执行的只读命令；其余命令一律阻断。
_READ_ONLY_PREFIXES = (
    "uname ",
    "test -e ",
    "test -f ",
    "stat ",
    "wc -c ",
    "ls ",
    "cat ",
)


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


class _UploadInterrupted(Exception):
    """进度回调抛出的内部中断信号。"""


class InterruptingTransport:
    """包装真实 SSH 传输；在指定上传比例处中断并阻断后续命令。"""

    def __init__(
        self,
        inner: Any,
        *,
        abort_fraction: float,
        target_remote_path: str,
    ) -> None:
        if not 0.0 < abort_fraction < 1.0:
            raise ValueError("abort_fraction must be between 0 and 1")
        self._inner = inner
        self._abort_fraction = abort_fraction
        self._target_remote_path = target_remote_path
        self.interrupted = False
        self.package_upload_attempted = False
        self.package_upload_completed = False
        self.sent_at_abort: int | None = None
        self.total_bytes: int | None = None
        self.commands_attempted: list[str] = []
        self.commands_blocked: list[str] = []

    def connect(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        timeout_s: float,
    ) -> None:
        """委托真实连接；不保存或记录密码。"""
        self._inner.connect(
            host=host,
            port=port,
            username=username,
            password=password,
            timeout_s=timeout_s,
        )

    def execute(
        self,
        command: str,
        *,
        timeout_s: float,
        sudo: bool = False,
    ) -> Any:
        """只允许只读命令；中断后拒绝一切命令。"""
        self.commands_attempted.append(command)
        if self.interrupted:
            self.commands_blocked.append(command)
            raise RemoteCommandError(
                "connection was closed by the injected upload interruption",
                stage="ssh",
            )
        if not command.startswith(_READ_ONLY_PREFIXES):
            self.commands_blocked.append(command)
            raise RemoteCommandError(
                f"command blocked by the H26 probe: {command}",
                stage="ssh",
            )
        return self._inner.execute(command, timeout_s=timeout_s, sudo=sudo)

    def upload(
        self,
        local_path: Path,
        remote_path: str,
        *,
        timeout_s: float,
        progress_callback: Any | None = None,
    ) -> None:
        """只允许测试包上传；到达比例后中断。"""
        if remote_path != self._target_remote_path:
            self.commands_blocked.append(f"upload {remote_path}")
            raise TransferError(
                f"upload blocked by the H26 probe: {remote_path}",
                stage="transfer",
            )
        self.package_upload_attempted = True
        threshold = self._abort_fraction

        def _progress(sent: int, total: int) -> None:
            if self.interrupted:
                raise _UploadInterrupted("already interrupted")
            if total > 0 and sent >= max(1, int(total * threshold)):
                self.interrupted = True
                self.sent_at_abort = sent
                self.total_bytes = total
                raise _UploadInterrupted(f"injected interruption after {sent}/{total} bytes")
            if progress_callback is not None:
                progress_callback(sent, total)

        try:
            self._inner.upload(
                local_path,
                remote_path,
                timeout_s=timeout_s,
                progress_callback=_progress,
            )
        except BaseException as exc:
            if self.interrupted:
                # 关闭失败不能掩盖注入结果
                with contextlib.suppress(Exception):
                    self._inner.close()
                raise TransferError(
                    "injected network interruption during upload after "
                    f"{self.sent_at_abort}/{self.total_bytes} bytes",
                    stage="transfer",
                ) from exc
            raise
        if self.interrupted:
            raise TransferError(
                "injected interruption flag set but upload returned",
                stage="transfer",
            )
        self.package_upload_completed = True

    def close(self) -> None:
        self._inner.close()


class _Cancellation:
    @property
    def is_cancelled(self) -> bool:
        return False

    def raise_if_cancelled(self, stage: str) -> None:
        del stage


def evaluate_result(
    *,
    failure_step: str | None,
    error_code: str | None,
    step_names: list[str],
    interrupted: bool,
    upload_completed: bool,
    commands_attempted: list[str],
    log_changed: bool,
    partial_removed: bool,
) -> dict[str, bool]:
    """按 H26 判据评估一次注入结果。"""
    transfer_failed = (
        failure_step is not None
        and error_code == ErrorCode.TRANSFER_FAILED.value
        and interrupted
        and not upload_completed
    )
    install_not_started = "upload_script" not in step_names and "run_install" not in step_names
    no_reboot = not any("reboot" in command.lower() for command in commands_attempted)
    checks = {
        "transfer_failed": transfer_failed,
        "install_not_started": install_not_started,
        "no_reboot": no_reboot,
        "install_log_unchanged": not log_changed,
        "partial_file_removed": partial_removed,
    }
    checks["succeeded"] = all(checks.values())
    return checks


def _run(command: str, session: Any, timeout_s: float) -> Any:
    return session.execute_command(command, timeout_s=timeout_s)


def _present(command_path: str, session: Any, timeout_s: float) -> bool:
    result = _run(
        f"test -e {command_path} && echo present || echo absent",
        session,
        timeout_s,
    )
    return "present" in result.stdout


def _stat(path: str, session: Any, timeout_s: float) -> str:
    result = _run(
        f"stat -c '%Y %s' {path} 2>/dev/null || echo absent",
        session,
        timeout_s,
    )
    return result.stdout.strip()


def _size(path: str, session: Any, timeout_s: float) -> int | None:
    result = _run(f"wc -c < {path} 2>/dev/null || echo absent", session, timeout_s)
    text = result.stdout.strip()
    return int(text) if text.isdigit() else None


def build_context(identity: Any, *, package_path: Path, timeout_s: float) -> UpgradeContext:
    return UpgradeContext(
        device=identity,
        versions=DeviceVersions(),
        target_version=Version.parse(DEFAULT_TARGET_VERSION),
        package_root=package_path.parent,
        flash_tool_dir=package_path.parent,
        command_timeout_s=timeout_s,
        transfer_timeout_s=timeout_s,
        flash_retry=0,
        cancellation=_Cancellation(),
    )


def probe(
    ip: str,
    config: AppConfig,
    *,
    package_path: Path,
    abort_fraction: float = DEFAULT_ABORT_FRACTION,
    normal_session_factory: Any | None = None,
    transport_factory: Any | None = None,
) -> dict[str, Any]:
    """执行一次 H26 注入并返回可序列化报告。"""
    if not package_path.is_file():
        raise UpgradeError(f"package does not exist: {package_path}", stage="package")

    installer_module.REMOTE_PACKAGE_NAME = TEST_PACKAGE_NAME
    installer_module.REMOTE_SCRIPT_PATH = TEST_SCRIPT_PATH

    normal_factory = normal_session_factory or XArmControllerFactory()
    normal = normal_factory.open(ip, config=config)
    fault = None
    lock_acquired = False
    steps: list[Step] = []
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    report = None
    wrapper: InterruptingTransport | None = None
    partial_removed = False
    try:
        steps.append(
            _step("connect-normal", lambda: normal.connect(config.common.connect_timeout_s))
        )
        if not steps[-1].ok:
            return _report(ip, config, package_path, steps, before, after, None, None)

        steps.append(_step("read-normal-architecture", normal.read_architecture))
        if not steps[-1].ok:
            return _report(ip, config, package_path, steps, before, after, None, None)
        steps.append(_step("read-normal-identity", normal.read_identity))
        if not steps[-1].ok:
            return _report(ip, config, package_path, steps, before, after, None, None)

        before = {
            "package_present": _present(TEST_PACKAGE_PATH, normal, config.common.command_timeout_s),
            "script_present": _present(TEST_SCRIPT_PATH, normal, config.common.command_timeout_s),
            "install_log": _stat(REMOTE_LOG_PATH, normal, config.common.command_timeout_s),
        }
        if before["package_present"] or before["script_present"]:
            steps.append(
                Step(
                    "precheck-test-paths-absent",
                    False,
                    detail=before,
                )
            )
            return _report(ip, config, package_path, steps, before, after, None, None)
        steps.append(Step("precheck-test-paths-absent", True, detail=before))

        normal.acquire_upgrade_lock()
        lock_acquired = True
        steps.append(Step("acquire-lock", True))

        inner = (transport_factory or ParamikoSshTransport)()
        wrapper = InterruptingTransport(
            inner,
            abort_fraction=abort_fraction,
            target_remote_path=TEST_PACKAGE_PATH,
        )
        fault_factory = XArmControllerFactory(transport_factory=lambda: wrapper)
        fault = fault_factory.open(ip, config=config)
        steps.append(
            _step("connect-fault-session", lambda: fault.connect(config.common.connect_timeout_s))
        )
        if not steps[-1].ok:
            return _report(ip, config, package_path, steps, before, after, None, wrapper)

        steps.append(_step("read-fault-architecture", fault.read_architecture))
        steps.append(_step("read-fault-identity", fault.read_identity))
        if not steps[-1].ok:
            return _report(ip, config, package_path, steps, before, after, None, wrapper)

        context = build_context(
            fault.read_identity(),
            package_path=package_path,
            timeout_s=config.common.command_timeout_s,
        )
        package = Package(
            item=UpgradeItemType.FIRMWARE,
            version=Version.parse(DEFAULT_TARGET_VERSION),
            path=package_path,
        )
        report = FirmwareInstaller().install(fault, context, package)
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
        if fault is not None:
            try:
                fault.close()
            except Exception as exc:
                steps.append(Step("close-fault-session", False, error=_error(exc)))
        try:
            after = {
                "package_size": _size(TEST_PACKAGE_PATH, normal, config.common.command_timeout_s),
                "script_present": _present(
                    TEST_SCRIPT_PATH, normal, config.common.command_timeout_s
                ),
                "install_log": _stat(REMOTE_LOG_PATH, normal, config.common.command_timeout_s),
            }
            cleanup = _run(
                f"rm -f {TEST_PACKAGE_PATH} {TEST_SCRIPT_PATH}",
                normal,
                config.common.command_timeout_s,
            )
            after["cleanup_exit_status"] = cleanup.exit_status
            after["package_present_after_cleanup"] = _present(
                TEST_PACKAGE_PATH, normal, config.common.command_timeout_s
            )
            after["script_present_after_cleanup"] = _present(
                TEST_SCRIPT_PATH, normal, config.common.command_timeout_s
            )
            partial_removed = (
                not after["package_present_after_cleanup"]
                and not after["script_present_after_cleanup"]
            )
        except Exception as exc:
            steps.append(Step("postcheck-cleanup", False, error=_error(exc)))
        if lock_acquired:
            try:
                normal.release_upgrade_lock()
                steps.append(Step("release-lock", True))
            except Exception as exc:
                steps.append(Step("release-lock", False, error=_error(exc)))
        try:
            normal.close()
            steps.append(Step("close-normal", True))
        except Exception as exc:
            steps.append(Step("close-normal", False, error=_error(exc)))

    return _report(ip, config, package_path, steps, before, after, report, wrapper, partial_removed)


def _step(name: str, action: Any) -> Step:
    try:
        return Step(name, True, detail=action())
    except Exception as exc:
        return Step(name, False, error=_error(exc))


def _error(exc: BaseException) -> dict[str, str]:
    code = getattr(exc, "code", None)
    value = getattr(code, "value", type(exc).__name__)
    return {"code": str(value), "message": str(exc)}


def _report(
    ip: str,
    config: AppConfig,
    package_path: Path,
    steps: list[Step],
    before: dict[str, Any],
    after: dict[str, Any],
    report: Any,
    wrapper: InterruptingTransport | None,
    partial_removed: bool = False,
) -> dict[str, Any]:
    log_changed = (
        before.get("install_log") != after.get("install_log")
        if before.get("install_log") and after.get("install_log")
        else True
    )
    step_names = [] if report is None else [step.name for step in report.steps]
    checks = evaluate_result(
        failure_step=None if report is None else report.failure_step,
        error_code=None if report is None else getattr(report.error_code, "value", None),
        step_names=step_names,
        interrupted=bool(wrapper and wrapper.interrupted),
        upload_completed=bool(wrapper and wrapper.package_upload_completed),
        commands_attempted=[] if wrapper is None else wrapper.commands_attempted,
        log_changed=log_changed,
        partial_removed=partial_removed,
    )
    if report is not None and not checks["succeeded"]:
        steps.append(Step("h26-checks", False, detail=checks))
    elif report is not None:
        steps.append(Step("h26-checks", True, detail=checks))
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "package": str(package_path),
        "package_size": package_path.stat().st_size if package_path.is_file() else None,
        "test_paths": {
            "package": TEST_PACKAGE_PATH,
            "script": TEST_SCRIPT_PATH,
        },
        "before": before,
        "after": after,
        "interruption": None
        if wrapper is None
        else {
            "attempted": wrapper.package_upload_attempted,
            "interrupted": wrapper.interrupted,
            "sent_at_abort": wrapper.sent_at_abort,
            "total_bytes": wrapper.total_bytes,
            "upload_completed": wrapper.package_upload_completed,
            "commands_attempted": wrapper.commands_attempted,
            "commands_blocked": wrapper.commands_blocked,
        },
        "install": None
        if report is None
        else {
            "failure_step": report.failure_step,
            "error_code": None if report.error_code is None else report.error_code.value,
            "reason": report.reason,
            "steps": step_names,
        },
        "checks": checks,
        "writes_performed": True,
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
    print(f"H26 上传中断注入：{report['ip']}")
    print("=" * 72)
    for step in report["steps"]:
        marker = "OK  " if step["ok"] else "FAIL"
        print(f"[{marker}] {step['name']}")
        if step["error"]:
            print(f"        [{step['error']['code']}] {step['error']['message']}")
    interruption = report["interruption"]
    if interruption:
        print("-" * 72)
        print(f"上传尝试：{interruption['attempted']}")
        print(
            f"已中断：{interruption['interrupted']} "
            f"({interruption['sent_at_abort']}/{interruption['total_bytes']} bytes)"
        )
        print(f"上传完成：{interruption['upload_completed']}")
    install = report["install"]
    if install:
        print("-" * 72)
        print(f"安装结果：{install['failure_step']} / {install['error_code']}")
        print(f"原因：{install['reason']}")
        print(f"步骤：{install['steps']}")
    print("-" * 72)
    for name, ok in report["checks"].items():
        print(f"[{'OK  ' if ok else 'FAIL'}] {name}")
    print("测试残包已清理；未执行安装脚本，未重启控制器。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="H26 上传中断故障注入；使用测试专用远端文件名，不执行安装。",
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
        help=f"固件包（默认 {DEFAULT_PACKAGE}）",
    )
    parser.add_argument(
        "--abort-fraction",
        type=float,
        default=DEFAULT_ABORT_FRACTION,
        help=f"中断时的上传比例（默认 {DEFAULT_ABORT_FRACTION}）",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    parser.add_argument(
        "--allow-interrupt-test",
        action="store_true",
        help="确认允许在真实设备上模拟上传中断；缺少时拒绝执行",
    )
    args = parser.parse_args(argv)

    if not args.allow_interrupt_test:
        print(
            "error: refusing to inject an upload interruption without --allow-interrupt-test",
            file=sys.stderr,
        )
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        config = load_config(args.config)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        report = probe(
            args.ip,
            config,
            package_path=Path(args.package),
            abort_fraction=args.abort_fraction,
        )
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
