"""Studio 安装脚本的离线沙箱预演。

只在本机临时目录内运行，不连接设备、不写任何生产路径。用途是在无法上真机
时确认脚本的**逻辑**（两层解包、关键文件检查、逐项移动、``config`` 覆盖），
并在脚本行为变化时立刻失败。

预演把脚本里的 ``/home/uf/install_studio.log`` 与 ``/tmp/linux`` 替换为沙箱
路径，其余逻辑逐字保留。
"""

from __future__ import annotations

import io
import shutil
import subprocess
import tarfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from xarm_upgrader.upgrades.studio.package import KEY_FILES
from xarm_upgrader.upgrades.studio.script import INSTALL_SCRIPT

_requires_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")

#: 与合成包内成员大小一致。
_KEY_SIZES = {"python": 8, "xarmcore": 9, "xarmdaemon": 10, "xarmjedi": 11}


def _to_bash_path(path: Path) -> str:
    """转成 bash 可用路径；Windows 必须经 cygpath，否则 tar 把 ``C:`` 当主机。"""
    resolver = shutil.which("cygpath")
    if resolver is None:
        return path.as_posix()
    completed = subprocess.run(
        [resolver, "-u", str(path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return completed.stdout.strip() or path.as_posix()


def _inner_tar() -> bytes:
    """构造内层 tar：4 个关键文件 + ``xarm/config/release_config.json``。"""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, size in _KEY_SIZES.items():
            data = b"x" * size
            info = tarfile.TarInfo(KEY_FILES[name][1])
            info.size = len(data)
            info.mode = 0o755
            archive.addfile(info, io.BytesIO(data))
        config = b'{"version": "2.0.2"}\n'
        info = tarfile.TarInfo("xarm/config/release_config.json")
        info.size = len(config)
        archive.addfile(info, io.BytesIO(config))
    return buffer.getvalue()


def _outer_tar() -> bytes:
    """构造外层 tar：``linux/version.txt`` + ``linux/xarm.tar.gz``。"""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        version = b"2.8.2\n"
        info = tarfile.TarInfo("linux/version.txt")
        info.size = len(version)
        archive.addfile(info, io.BytesIO(version))
        inner = _inner_tar()
        info = tarfile.TarInfo("linux/xarm.tar.gz")
        info.size = len(inner)
        archive.addfile(info, io.BytesIO(inner))
    return buffer.getvalue()


def _rewrite(script: str, sandbox: str) -> str:
    """把脚本中的生产绝对路径替换为沙箱路径。"""
    rewritten = script
    for old, new in (
        ("/home/uf/install_studio.log", f"{sandbox}/home/uf/install_studio.log"),
        ("rm -rf /tmp/linux", f"rm -rf {sandbox}/tmp/linux"),
        ("tar -xhf $1 -C /tmp", f"tar -xhf $1 -C {sandbox}/tmp"),
        (
            "tar -xhf /tmp/linux/xarm.tar.gz -C /tmp/linux",
            f"tar -xhf {sandbox}/tmp/linux/xarm.tar.gz -C {sandbox}/tmp/linux",
        ),
        ("unpack_path=/tmp/linux/xarm", f"unpack_path={sandbox}/tmp/linux/xarm"),
    ):
        if old not in rewritten:
            raise AssertionError(f"install script no longer contains expected line: {old!r}")
        rewritten = rewritten.replace(old, new)
    return rewritten


@pytest.fixture
def sandbox(tmp_path: Path) -> Iterator[Path]:
    """建立与真机一致的目录布局。"""
    root = tmp_path / "sandbox"
    upload = root / "home/uf/.UFACTORY"
    upload.mkdir(parents=True)
    target = upload / "xarm"
    (target / "config").mkdir(parents=True)
    (target / "config/release_config.json").write_text('{"version": "2.0.2"}\n', encoding="utf-8")
    (root / "tmp").mkdir()
    package = upload / "xarmstudio-aarch64-2.8.2.tar.gz"
    package.write_bytes(_outer_tar())
    yield root
    shutil.rmtree(root, ignore_errors=True)


def _run(sandbox: Path) -> subprocess.CompletedProcess[str]:
    """在沙箱内执行改写后的安装脚本。"""
    bash_root = _to_bash_path(sandbox)
    script = sandbox / "install_studio.sh"
    # 关键文件检查那几行用 ``"$unpack_path/software/..."`` 的相对形式，
    # 只替换 ``unpack_path`` 变量即可，无需改其余逻辑。
    script.write_text(_rewrite(INSTALL_SCRIPT, bash_root), encoding="utf-8", newline="\n")
    package = sandbox / "home/uf/.UFACTORY/xarmstudio-aarch64-2.8.2.tar.gz"
    target = sandbox / "home/uf/.UFACTORY/xarm"
    return subprocess.run(
        [
            shutil.which("bash") or "bash",
            _to_bash_path(script),
            _to_bash_path(package),
            _to_bash_path(target),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@_requires_bash
def test_script_installs_all_key_files(sandbox: Path) -> None:
    """正常布局：4 个关键文件与 ``config`` 落位，包被删除，临时目录清理。"""
    result = _run(sandbox)

    assert result.returncode == 0, result.stderr
    target = sandbox / "home/uf/.UFACTORY/xarm"
    installed = {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()}
    for _, member in KEY_FILES.values():
        assert member.removeprefix("xarm/") in installed
    assert "config/release_config.json" in installed
    assert not (sandbox / "home/uf/.UFACTORY/xarmstudio-aarch64-2.8.2.tar.gz").exists()
    assert not (sandbox / "tmp/linux").exists()


@_requires_bash
def test_script_removes_previous_software_directory(sandbox: Path) -> None:
    """脚本会整体替换 ``software``，旧文件不得残留。"""
    stale = sandbox / "home/uf/.UFACTORY/xarm/software/old_file.bin"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"stale")

    result = _run(sandbox)

    assert result.returncode == 0, result.stderr
    assert not stale.exists()


@_requires_bash
def test_script_fails_when_package_lacks_controller_binaries(sandbox: Path) -> None:
    """包内缺少关键文件时脚本必须以非零退出。"""
    package = sandbox / "home/uf/.UFACTORY/xarmstudio-aarch64-2.8.2.tar.gz"
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        config = b"{}\n"
        info = tarfile.TarInfo("xarm/config/release_config.json")
        info.size = len(config)
        archive.addfile(info, io.BytesIO(config))
    inner = buffer.getvalue()
    outer = io.BytesIO()
    with tarfile.open(fileobj=outer, mode="w:gz") as archive:
        version = b"2.8.2\n"
        info = tarfile.TarInfo("linux/version.txt")
        info.size = len(version)
        archive.addfile(info, io.BytesIO(version))
        info = tarfile.TarInfo("linux/xarm.tar.gz")
        info.size = len(inner)
        archive.addfile(info, io.BytesIO(inner))
    package.write_bytes(outer.getvalue())
    package.chmod(0o644)

    result = _run(sandbox)

    assert result.returncode == 1
    log = (sandbox / "home/uf/install_studio.log").read_text(encoding="utf-8")
    assert "is not in package or is null" in log


@_requires_bash
def test_script_exits_zero_even_if_config_move_fails(sandbox: Path) -> None:
    """已知缺陷：``config`` 目录不存在时 ``mv`` 失败但脚本仍以 0 退出。

    这一行为来自生产脚本的 ``set +e`` 包裹循环，本任务不改脚本本体；安装器
    依靠独立的 ``_verify_key_files`` 与安装前留存配置来兜底。此用例锁定该
    事实，避免将来误以为脚本自身能发现该错误。
    """
    shutil.rmtree(sandbox / "home/uf/.UFACTORY/xarm/config")

    result = _run(sandbox)

    assert result.returncode == 0
    # 关键文件仍应就位，只是 config 那一步没写进去。
    assert (sandbox / "home/uf/.UFACTORY/xarm/software/xarmcore/xarmcore").is_file()
    assert not (sandbox / "home/uf/.UFACTORY/xarm/config").exists()
