"""在本地沙箱内预演固件安装脚本（不连接任何设备）。

用途：在真机执行前先验证 ``INSTALL_SCRIPT`` 的解包、控制器识别、文件替换、
运行文件创建和退出码逻辑，避免为了"试一下"而改动控制器现场。

安全边界：

* 只在调用方给出的临时沙箱目录内运行，不连接设备、不发起网络请求、
  不通过 SSH 写任何文件；
* 生产脚本中的三处绝对路径（日志、解包目录、``tar -C`` 目录）在预演副本
  中被替换为沙箱路径，其余逻辑逐字保留；
* 若脚本出现新的未替换绝对路径，预演直接报错，不静默带过。

用法::

    python scripts/rehearse_install_script.py
    python scripts/rehearse_install_script.py --axis 7 --device-type 8 --json

退出码：脚本以 0 退出为 0，脚本失败为 1，预演前置条件不满足为 2。
"""

from __future__ import annotations

import argparse
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from xarm_upgrader.upgrades.firmware.installer import INSTALL_SCRIPT

PRODUCTION_LOG_PATH = "/home/uf/install_firmware.log"
PRODUCTION_UNPACK_DIR = "/tmp/xarmcontroller"
PRODUCTION_TAR_ROOT = "-C /tmp"
RUN_FILE_NAME = "xArmX3-controler"
REHEARSAL_TIMEOUT_S = 120.0


class RehearsalError(RuntimeError):
    """预演前置条件不满足（缺少 bash、出现未替换的生产路径等）。"""


@dataclass(frozen=True, slots=True)
class RehearsalResult:
    """一次离线预演的结果。"""

    exit_code: int
    log_text: str
    target_dir: Path
    package_path: Path
    stdout: str
    stderr: str

    @property
    def package_removed(self) -> bool:
        """安装脚本解包后会 ``rm -f $1``，用于确认执行到该步骤。"""
        return not self.package_path.exists()


def _to_bash_path(path: Path) -> str:
    """把路径转成 bash 可用的形式。

    Windows 上 GNU tar 会把 ``C:/...`` 误认为远程主机，因此优先用
    ``cygpath -u`` 转成 MSYS 路径（如 ``/tmp/...``）；非 Windows 直接使用。
    """
    resolver = shutil.which("cygpath")
    if resolver is None:
        return Path(path).as_posix()
    completed = subprocess.run(
        [resolver, "-u", str(path)],
        capture_output=True,
        text=True,
        timeout=REHEARSAL_TIMEOUT_S,
        check=False,
    )
    converted = completed.stdout.strip()
    if converted:
        return converted
    return Path(path).as_posix()


def rewrite_script(script: str, sandbox: str) -> str:
    """把脚本里的生产绝对路径替换为沙箱路径。

    只替换固定字面量。替换前先确认脚本里**没有**超出预期的新绝对路径：
    生产脚本一旦新增路径，预演会写到沙箱外或漏替换，必须直接失败。
    """
    _check_production_paths(script)
    sandbox_path = sandbox.rstrip("/")
    unpack_root = f"{sandbox_path}/tmp"
    replacements = (
        (PRODUCTION_LOG_PATH, f"{sandbox_path}/home/uf/install_firmware.log"),
        (f"rm -rf {PRODUCTION_UNPACK_DIR}", f"rm -rf {unpack_root}/xarmcontroller"),
        (f"unpack_path={PRODUCTION_UNPACK_DIR}", f"unpack_path={unpack_root}/xarmcontroller"),
        (f"tar -xhf $1 {PRODUCTION_TAR_ROOT}", f"tar -xhf $1 -C {unpack_root}"),
    )
    rewritten = script
    for old, new in replacements:
        if old not in rewritten:
            raise RehearsalError(f"install script no longer contains the expected line: {old!r}")
        rewritten = rewritten.replace(old, new)
    return rewritten


#: 生产脚本允许出现的绝对路径；多一个都算脚本被改动，需要人工复核。
ALLOWED_PRODUCTION_PATHS = frozenset({PRODUCTION_LOG_PATH, PRODUCTION_UNPACK_DIR, "/tmp"})
#: 只匹配"真正的绝对路径"：排除引号紧邻的路径片段（如 ``$2"/xArmX3-controler"``），
#: 它们相对 ``$2`` 而不是相对 ``/``。
_ABSOLUTE_PATH = re.compile(r"(?<![\w/\"'])/[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)*")


def _check_production_paths(script: str) -> None:
    """确认生产脚本只包含已知绝对路径，没有新增未覆盖的路径。"""
    body = _strip_shebang(script)
    found = {match.group(0) for match in _ABSOLUTE_PATH.finditer(body)}
    unexpected = sorted(found - ALLOWED_PRODUCTION_PATHS)
    if unexpected:
        raise RehearsalError(
            "install script contains absolute paths the rehearsal does not sandbox: "
            + ", ".join(unexpected)
        )


def _strip_shebang(script: str) -> str:
    """去掉 shebang 行：``#!/bin/bash`` 是解释器路径，不是生产数据路径。"""
    lines = script.splitlines(keepends=True)
    if lines and lines[0].startswith("#!"):
        return "".join(lines[1:])
    return script


def build_package(root: Path, files: dict[str, bytes]) -> Path:
    """按 ``xarmcontroller/`` 顶层目录打包，模拟生产控制器包结构。"""
    package = Path(root) / "rehearsal-package.tar.gz"
    with tarfile.open(package, "w:gz") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name=f"xarmcontroller/{name}")
            info.size = len(data)
            info.mode = 0o755
            archive.addfile(info, io.BytesIO(data))
    return package


def rehearse(
    package: Path,
    *,
    axis: int,
    device_type: int,
    sandbox: Path,
) -> RehearsalResult:
    """在 ``sandbox`` 内运行改写后的安装脚本。

    预演用 ``bash <script>`` 启动，而不是依赖文件执行位：执行权限属于
    真机侧行为，已由单元测试覆盖；此处只验证脚本逻辑本身。
    """
    sandbox_path = Path(sandbox).resolve()
    bash = shutil.which("bash")
    if bash is None:
        raise RehearsalError("bash is required for the offline rehearsal")
    package_path = Path(package).resolve()
    if not package_path.is_file():
        raise RehearsalError(f"package does not exist: {package_path}")

    target_dir = sandbox_path / "home/uf/xArm"
    (sandbox_path / "tmp").mkdir(parents=True, exist_ok=True)
    target_dir.mkdir(parents=True, exist_ok=True)

    bash_sandbox = _to_bash_path(sandbox_path)
    script_path = sandbox_path / "install_firmware.sh"
    script_path.write_text(
        rewrite_script(INSTALL_SCRIPT, bash_sandbox),
        encoding="utf-8",
        newline="\n",
    )
    # 参数全部是受控常量与沙箱路径，不拼接 shell 字符串。
    completed = subprocess.run(
        [
            bash,
            _to_bash_path(script_path),
            _to_bash_path(package_path),
            _to_bash_path(target_dir),
            str(axis),
            str(device_type),
        ],
        cwd=sandbox_path,
        capture_output=True,
        text=True,
        timeout=REHEARSAL_TIMEOUT_S,
        check=False,
    )
    log_path = sandbox_path / "home/uf/install_firmware.log"
    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
    return RehearsalResult(
        exit_code=completed.returncode,
        log_text=log_text,
        target_dir=target_dir,
        package_path=package_path,
        stdout=completed.stdout,
        stderr=completed.stderr,
    )


def _summarise(result: RehearsalResult) -> dict[str, object]:
    """把预演结果整理为可序列化字典。"""
    return {
        "exit_code": result.exit_code,
        "package_removed": result.package_removed,
        "target_dir": str(result.target_dir),
        "target_files": sorted(p.name for p in result.target_dir.iterdir()),
        "run_file_exists": (result.target_dir / RUN_FILE_NAME).exists(),
        "log_tail": result.log_text.splitlines()[-10:],
        "stderr": result.stderr.strip(),
    }


def main(argv: Sequence[str] | None = None) -> int:
    """运行离线预演并返回退出码。"""
    parser = argparse.ArgumentParser(
        prog="rehearse_install_script.py",
        description="Run the firmware install script inside a local sandbox only.",
    )
    parser.add_argument("--axis", type=int, default=6, help="axis count passed to the script")
    parser.add_argument(
        "--device-type", type=int, default=6, help="device type passed to the script"
    )
    parser.add_argument(
        "--package",
        type=Path,
        help="existing tar.gz package; a synthetic package is built when omitted",
    )
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    parser.add_argument("--keep", action="store_true", help="keep the sandbox directory")
    args = parser.parse_args(argv)

    sandbox = Path(tempfile.mkdtemp(prefix="xarm-install-rehearsal-"))
    try:
        package = args.package
        if package is None:
            package = build_package(
                sandbox,
                {
                    f"xarm{args.axis}-type{args.device_type}-controller": b"rehearsal-binary\n",
                    "runtime.txt": b"rehearsal-runtime\n",
                },
            )
        result = rehearse(
            package,
            axis=args.axis,
            device_type=args.device_type,
            sandbox=sandbox,
        )
        summary = _summarise(result)
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            print(f"exit_code: {result.exit_code}")
            print(f"package_removed: {result.package_removed}")
            print(f"target_files: {', '.join(summary['target_files'])}")  # type: ignore[arg-type]
            print(f"run_file_exists: {summary['run_file_exists']}")
            print(f"sandbox: {sandbox}")
        return 0 if result.exit_code == 0 else 1
    except RehearsalError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        if not args.keep:
            shutil.rmtree(sandbox, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
