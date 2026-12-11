"""H30 包损坏（本地预检）。

用途：验证坏包在**连接设备之前**被本地预检阻断，并记录当前不对
“结构合法但内容被改动”的包做 SHA256 防篡改校验——生产工具
``xarm_new_product_tool`` 也没有该能力，SHA256 只用于报告留痕。

两个用例：

1. ``truncated``：把真实固件包截断成不可读归档；本地预检必须失败，
   ``run_upgrade()`` 不得创建批次或连接设备；真实 CLI ``--check`` 返回
   资源错误。
2. ``modified``：重新打包并修改控制器二进制，归档结构合法但文件
   SHA256 与原件不同。该用例只作行为记录：当前会被接受，与生产工具
   一致，不属于 H30 的失败判据。

安全边界：

* 只操作项目内临时副本，不改动真实发布包；
* 不连接任何设备：正常路径用 ``SpyFactory`` 记录并阻止 ``open()``；
* 不获取锁、不上传、不安装、不烧写、不重启；
* 必须显式传 ``--allow-package-integrity-test``。

用法::

    python scripts/hardware_corrupt_package.py --ip 192.168.1.76 \
        --allow-package-integrity-test
    python scripts/hardware_corrupt_package.py --ip 192.168.1.76 \
        --allow-package-integrity-test --json

退出码：``0`` 截断坏包被本地预检阻断且未连接设备；``1`` 任一检查失败；
``2`` 参数、配置、依赖或授权错误。
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import xarm_upgrader.api as api_module
from xarm_upgrader.api import run_upgrade
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.enums.device import Architecture, ArmModel, ControllerModel
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import ConnectionError as DeviceConnectionError
from xarm_upgrader.domain.exceptions import UpgradeError
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.exit_codes import ExitCode
from xarm_upgrader.upgrades.package_validation import PackageValidator

DEFAULT_IP = "192.168.1.76"
DEFAULT_PACKAGE = "packages/firmware/xarmcontroller-aarch64-2.8.2.tar.gz"
DEFAULT_TARGET_VERSION = "2.8.2"
DEFAULT_AXIS = 6
DEFAULT_DEVICE_TYPE = 6

#: 截断后保留的字节数；gzip 头之后必然不可读。
TRUNCATED_BYTES = 64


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


def sha256_of(path: Path) -> str:
    """流式计算文件 SHA256。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_truncated_package(source: Path, target: Path) -> None:
    """写入截断副本，模拟传输/存储损坏。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(source.read_bytes()[:TRUNCATED_BYTES])


def write_modified_package(source: Path, target: Path) -> None:
    """重新打包并修改控制器二进制，保证归档结构合法但内容已变。

    直接翻转压缩字节可能破坏 tar 头，被结构校验发现；这里改为解包后
    给控制器二进制追加一个字节再重新打包，专门验证“结构合法但 SHA
    不匹配”的篡改包。
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(source, "r:*") as src:
        members = src.getmembers()
        chosen = next(
            (
                member.name
                for member in members
                if member.isreg() and member.name.rsplit("/", 1)[-1].endswith("-controller")
            ),
            None,
        )
        if chosen is None:
            raise ValueError(f"package {source} has no controller member to modify")
        with tarfile.open(target, "w:gz") as dst:
            for member in members:
                if not member.isreg():
                    dst.addfile(member)
                    continue
                handle = src.extractfile(member)
                assert handle is not None
                data = handle.read()
                if member.name == chosen:
                    data += b"\x00"
                    member.size = len(data)
                dst.addfile(member, io.BytesIO(data))


def write_config(root: Path, *, version: str) -> Path:
    """写出只启用固件的临时配置；所有包都在 ``root/packages`` 下。"""
    path = root / "upgrade_config.ini"
    path.write_text(
        "[common]\n"
        "ip_file = ips.txt\n"
        "items = firmware\n"
        "reboot_wait_s = 180\n"
        "connect_timeout_s = 10\n"
        "command_timeout_s = 60\n"
        "retry = 1\n"
        "flash_retry = 0\n"
        "log_dir = log\n"
        "\n"
        "[Paths]\n"
        "package_root = packages\n"
        "flash_tool_dir = tools\n"
        "\n"
        "[Versions]\n"
        f"firmware_xarm = {version}\n",
        encoding="utf-8",
    )
    return path


class SpyFactory:
    """记录连接尝试并立即拒绝，确保探针绝不接触真实设备。"""

    def __init__(self) -> None:
        self.open_calls: list[str] = []

    def open(self, ip: str, *, config: Any) -> Any:
        del config
        self.open_calls.append(ip)
        raise DeviceConnectionError(
            "connection blocked by the H30 probe",
            stage="probe",
        )


def _error(exc: BaseException) -> dict[str, str]:
    code = getattr(exc, "code", None)
    value = getattr(code, "value", type(exc).__name__)
    return {"code": str(value), "message": str(exc)}


def local_validation(config: Any) -> dict[str, Any]:
    """执行本地资源预检；返回失败信息或通过。"""
    try:
        report = PreflightService().validate_local_resources(config)
    except UpgradeError as exc:
        return {"passed": False, "error": _error(exc)}
    return {"passed": True, "checked": len(report.checked)}


def run_upgrade_with_spy(config: Any, ip: str) -> dict[str, Any]:
    """调用真实 ``run_upgrade``，但用 SpyFactory 阻止任何连接。"""
    spy = SpyFactory()
    outcome: dict[str, Any] = {"raised": None, "open_calls": 0}
    with patch.object(api_module, "XArmControllerFactory", lambda **_: spy):
        try:
            run_upgrade(ips=[ip], config=config)
        except UpgradeError as exc:
            outcome["raised"] = _error(exc)
        finally:
            outcome["open_calls"] = len(spy.open_calls)
    return outcome


def cli_check(config_path: Path) -> dict[str, Any]:
    """运行真实 CLI 的 ``--check``，它只做本地校验。"""
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "xarm_upgrader",
            "--check",
            "--config",
            str(config_path),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    output = (completed.stdout or "") + (completed.stderr or "")
    return {
        "exit_code": completed.returncode,
        "output": output.strip()[-2000:],
        "has_resource_invalid": ErrorCode.RESOURCE_INVALID.value in output,
    }


def resolve_firmware(
    config_root: Path,
    *,
    version: str,
    axis: int,
    device_type: int,
) -> dict[str, Any]:
    """用生产解析器读取包；验证结构合法但内容被改动的包是否被接受。"""
    device = DeviceInfo(
        ip="192.168.1.76",
        arm_sn="XS130510D43A04",
        arm_model=ArmModel.XS1305,
        controller_sn="DG100022050L01",
        controller_model=ControllerModel.DG1000,
        architecture=Architecture.AARCH64,
        axis_count=axis,
        device_type=device_type,
    )
    try:
        resolved = PackageValidator().resolve(
            UpgradeItemType.FIRMWARE,
            Version.parse(version),
            device=device,
            versions=DeviceVersions(),
            package_root=config_root,
        )
    except UpgradeError as exc:
        return {"accepted": False, "error": _error(exc)}
    return {
        "accepted": True,
        "path": str(resolved.package.path),
        "sha256": resolved.package.sha256,
        "size_bytes": resolved.package.size_bytes,
    }


def evaluate_result(
    *,
    corrupt_validation: dict[str, Any],
    corrupt_cli: dict[str, Any],
    corrupt_run: dict[str, Any],
) -> dict[str, Any]:
    """按 H30 判据评估结果。

    生产工具（``xarm_new_product_tool``）没有 SHA256/MD5 防篡改校验，
    只做上传后文件大小比对；本工具与其保持一致。因此 H30 只要求
    “截断/不可读归档在连接设备前被本地预检阻断”，不要求识别结构合法
    但内容被改动的包。SHA256 仅用于报告留痕。
    """
    corrupt_error = corrupt_validation.get("error") or {}
    corrupt_blocked = (
        corrupt_validation.get("passed") is False
        and corrupt_error.get("code") == ErrorCode.RESOURCE_INVALID.value
    )
    corrupt_cli_ok = corrupt_cli.get("exit_code") == int(ExitCode.CONFIGURATION_ERROR) and bool(
        corrupt_cli.get("has_resource_invalid")
    )
    corrupt_run_error = corrupt_run.get("raised") or {}
    corrupt_before_connect = (
        corrupt_run_error.get("code") == ErrorCode.RESOURCE_INVALID.value
        and corrupt_run.get("open_calls") == 0
    )
    checks: dict[str, Any] = {
        "corrupt_archive_blocked": corrupt_blocked,
        "corrupt_cli_blocks": corrupt_cli_ok,
        "corrupt_blocked_before_connect": corrupt_before_connect,
        "succeeded": all((corrupt_blocked, corrupt_cli_ok, corrupt_before_connect)),
    }
    return checks


def probe(
    ip: str,
    *,
    package_path: Path,
    version: str,
    axis: int,
    device_type: int,
) -> dict[str, Any]:
    """执行 H30 两个用例；全程只读本地文件，不连接设备。"""
    if not package_path.is_file():
        raise UpgradeError(f"package does not exist: {package_path}", stage="package")
    package_name = package_path.name
    original_sha = sha256_of(package_path)

    with tempfile.TemporaryDirectory(prefix="xarm-h30-") as temp_dir:
        root = Path(temp_dir)
        corrupt_dir = root / "corrupt"
        modified_dir = root / "modified"
        corrupt_pkg = corrupt_dir / "packages" / "firmware" / package_name
        modified_pkg = modified_dir / "packages" / "firmware" / package_name
        write_truncated_package(package_path, corrupt_pkg)
        write_modified_package(package_path, modified_pkg)
        corrupt_config_path = write_config(corrupt_dir, version=version)
        modified_config_path = write_config(modified_dir, version=version)
        corrupt_config = load_config(corrupt_config_path)
        modified_config = load_config(modified_config_path)

        corrupt_validation = local_validation(corrupt_config)
        corrupt_cli = cli_check(corrupt_config_path)
        corrupt_run = run_upgrade_with_spy(corrupt_config, ip)

        modified_validation = local_validation(modified_config)
        modified_resolve = resolve_firmware(
            modified_config.paths.package_root,
            version=version,
            axis=axis,
            device_type=device_type,
        )
        modified_run = run_upgrade_with_spy(modified_config, ip)
        modified_sha = sha256_of(modified_pkg)

    checks = evaluate_result(
        corrupt_validation=corrupt_validation,
        corrupt_cli=corrupt_cli,
        corrupt_run=corrupt_run,
    )
    return {
        "ip": ip,
        "package": str(package_path),
        "original_sha256": original_sha,
        "corrupt": {
            "validation": corrupt_validation,
            "cli_check": corrupt_cli,
            "run_upgrade": corrupt_run,
        },
        "modified": {
            "sha256": modified_sha,
            "validation": modified_validation,
            "resolver": modified_resolve,
            "run_upgrade": modified_run,
            "accepted_by_design": True,
        },
        "checks": checks,
        "writes_performed": [],
        "notes": [
            "corrupt archive is rejected locally before any device connection",
            "production tool has no SHA/MD5 anti-tamper check; SHA256 is report-only",
            "a structurally valid modified archive is accepted, matching production behavior",
        ],
    }


def exit_code(report: dict[str, Any]) -> int:
    """坏包在连接前被本地预检阻断即返回 0。"""
    return int(ExitCode.SUCCESS) if report["checks"]["succeeded"] else int(ExitCode.FAILURE)


def _print_human(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"H30 包损坏（本地预检）：{report['package']}")
    print("=" * 72)
    print(f"原始 SHA256: {report['original_sha256']}")
    print("-" * 72)
    print("用例 1：截断归档")
    print(f"  本地预检: {json.dumps(report['corrupt']['validation'], ensure_ascii=False)}")
    print(
        "  CLI --check: exit="
        f"{report['corrupt']['cli_check']['exit_code']} "
        f"resource_invalid={report['corrupt']['cli_check']['has_resource_invalid']}"
    )
    print(f"  run_upgrade: {json.dumps(report['corrupt']['run_upgrade'], ensure_ascii=False)}")
    print("-" * 72)
    print("用例 2：重新打包并修改控制器二进制（行为记录，非判据）")
    print(f"  新 SHA256: {report['modified']['sha256']}")
    print(f"  本地预检: {json.dumps(report['modified']['validation'], ensure_ascii=False)}")
    print(f"  解析器: {json.dumps(report['modified']['resolver'], ensure_ascii=False)}")
    print(f"  run_upgrade: {json.dumps(report['modified']['run_upgrade'], ensure_ascii=False)}")
    print("-" * 72)
    for name, ok in report["checks"].items():
        print(f"[{'OK  ' if ok else 'FAIL'}] {name}")
    print("SHA256 只用于报告留痕；生产工具同样没有 SHA 防篡改校验。")
    print("未连接设备、未获取锁、未上传、未安装、未烧写、未重启。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="H30 包损坏本地预检；只读本地副本，不连接设备。",
    )
    parser.add_argument("--ip", default=DEFAULT_IP, help=f"目标 IP（默认 {DEFAULT_IP}）")
    parser.add_argument(
        "--package",
        default=DEFAULT_PACKAGE,
        help=f"真实固件包（默认 {DEFAULT_PACKAGE}）",
    )
    parser.add_argument(
        "--version",
        default=DEFAULT_TARGET_VERSION,
        help=f"目标版本（默认 {DEFAULT_TARGET_VERSION}）",
    )
    parser.add_argument("--axis", type=int, default=DEFAULT_AXIS, help="轴数")
    parser.add_argument("--device-type", type=int, default=DEFAULT_DEVICE_TYPE, help="机型编号")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    parser.add_argument(
        "--allow-package-integrity-test",
        action="store_true",
        help="确认允许构造坏包副本；缺少时拒绝执行",
    )
    args = parser.parse_args(argv)

    if not args.allow_package_integrity_test:
        print(
            "error: refusing to run the package integrity probe without "
            "--allow-package-integrity-test",
            file=sys.stderr,
        )
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        report = probe(
            args.ip,
            package_path=Path(args.package),
            version=args.version,
            axis=args.axis,
            device_type=args.device_type,
        )
    except ModuleNotFoundError as exc:
        print(f"error: 缺少依赖: {exc}", file=sys.stderr)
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
