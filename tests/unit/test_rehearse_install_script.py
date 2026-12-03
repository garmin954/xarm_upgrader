"""固件安装脚本离线预演工具的单元测试。

这些测试只在本机沙箱内运行，不连接设备，也不写到任何生产路径。
"""

from __future__ import annotations

import importlib.util
import io
import shutil
import sys
import tarfile
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from xarm_upgrader.upgrades.firmware.installer import INSTALL_SCRIPT

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "rehearse_install_script.py"
_requires_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")


def _load_script() -> ModuleType:
    """按文件路径加载预演脚本模块。

    先注册到 ``sys.modules`` 再执行：脚本用了 ``from __future__ import
    annotations`` 和 ``slots=True`` 的 dataclass，未注册时 dataclass 无法
    解析字符串注解。
    """
    spec = importlib.util.spec_from_file_location("rehearse_install_script", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    return module


@pytest.fixture(scope="module")
def rehearsal() -> ModuleType:
    return _load_script()


@pytest.fixture
def sandbox(tmp_path: Path, rehearsal: ModuleType) -> Iterator[Path]:
    """给出一个与生产目录结构一致的沙箱。"""
    del rehearsal
    path = tmp_path / "sandbox"
    (path / "home/uf/xArm").mkdir(parents=True)
    (path / "tmp").mkdir()
    yield path


def _package(path: Path, files: dict[str, bytes]) -> Path:
    """按 ``xarmcontroller/`` 顶层目录打包。"""
    package = path / "package.tar.gz"
    with tarfile.open(package, "w:gz") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name=f"xarmcontroller/{name}")
            info.size = len(data)
            info.mode = 0o755
            archive.addfile(info, io.BytesIO(data))
    return package


def test_production_script_still_has_expected_paths() -> None:
    """预演假设的三个生产路径必须仍然存在于生产脚本里。"""
    assert "/home/uf/install_firmware.log" in INSTALL_SCRIPT
    assert "rm -rf /tmp/xarmcontroller" in INSTALL_SCRIPT
    assert "unpack_path=/tmp/xarmcontroller" in INSTALL_SCRIPT
    assert "tar -xhf $1 -C /tmp" in INSTALL_SCRIPT


def test_rewrite_replaces_every_production_path(rehearsal: ModuleType, sandbox: Path) -> None:
    """改写后不得残留生产路径，逻辑部分保持原样。"""
    repertoire = sandbox.as_posix()
    script = rehearsal.rewrite_script(INSTALL_SCRIPT, repertoire)
    # 沙箱路径本身含 ``home/uf``，因此按"重定向到生产日志路径"的完整片段判断。
    assert f"> {repertoire}/home/uf/install_firmware.log" in script
    assert "> /home/uf/install_firmware.log" not in script
    assert f"rm -rf {repertoire}/tmp/xarmcontroller" in script
    assert f"unpack_path={repertoire}/tmp/xarmcontroller" in script
    assert f"tar -xhf $1 -C {repertoire}/tmp" in script
    # 逻辑片段逐字保留
    for fragment in (
        "controller_is_exists=0",
        "xarm$3-type$4-controller",
        "xArmX3-controler",
        "chmod a+x $2/xarm*-controller",
    ):
        assert fragment in script


def test_rewrite_refuses_new_absolute_path(rehearsal: ModuleType, sandbox: Path) -> None:
    """脚本新增未沙箱化的绝对路径时必须失败，而不是悄悄写到沙箱外。"""
    tampered = INSTALL_SCRIPT.replace(
        'echo "start install"',
        'touch /var/log/rehearsal-leak\necho "start install"',
    )
    with pytest.raises(rehearsal.RehearsalError, match="/var/log/rehearsal-leak"):
        rehearsal.rewrite_script(tampered, sandbox.as_posix())


def test_rewrite_refuses_missing_expected_line(rehearsal: ModuleType, sandbox: Path) -> None:
    """生产脚本结构变化（缺少固定行）时失败，避免用错误假设预演。"""
    tampered = INSTALL_SCRIPT.replace("    rm -rf /tmp/xarmcontroller\n", "")
    with pytest.raises(rehearsal.RehearsalError, match="no longer contains"):
        rehearsal.rewrite_script(tampered, sandbox.as_posix())


def test_rewrite_ignores_quoted_relative_fragments(rehearsal: ModuleType, sandbox: Path) -> None:
    """``$2"/xArmX3-controler"`` 是相对 $2 的片段，不能被当成生产绝对路径。"""
    script = rehearsal.rewrite_script(INSTALL_SCRIPT, sandbox.as_posix())
    assert "run_file=$2" in script


@_requires_bash
def test_rehearsal_installs_package_end_to_end(rehearsal: ModuleType, sandbox: Path) -> None:
    """正常包：脚本以 0 退出，控制器替换到位，运行文件创建，包被删除。"""
    package = _package(
        sandbox,
        {
            "xarm6-type6-controller": b"controller\n",
            "runtime.txt": b"runtime\n",
        },
    )

    result = rehearsal.rehearse(package, axis=6, device_type=6, sandbox=sandbox)

    assert result.exit_code == 0
    assert result.package_removed is True
    assert result.stderr == ""
    names = sorted(path.name for path in result.target_dir.iterdir())
    assert names == ["runtime.txt", "xArmX3-controler", "xarm6-type6-controller"]
    assert "controller_is_exists: 1" in result.log_text


@_requires_bash
def test_rehearsal_fails_closed_without_controller_binary(
    rehearsal: ModuleType, sandbox: Path
) -> None:
    """包内没有控制器二进制：脚本以 1 退出，且不改动目标目录。"""
    package = _package(sandbox, {"other.bin": b"x\n"})

    result = rehearsal.rehearse(package, axis=6, device_type=6, sandbox=sandbox)

    assert result.exit_code == 1
    assert list(result.target_dir.iterdir()) == []
    assert "controller is not in pack, exit" in result.log_text


@_requires_bash
def test_rehearsal_uses_axis_and_device_type_for_controller_name(
    rehearsal: ModuleType, sandbox: Path
) -> None:
    """控制器文件名必须来自传入的轴数与机型。"""
    package = _package(sandbox, {"xarm7-type8-controller": b"controller\n"})

    result = rehearsal.rehearse(package, axis=7, device_type=8, sandbox=sandbox)

    assert result.exit_code == 0
    assert (result.target_dir / "xarm7-type8-controller").is_file()


@_requires_bash
def test_main_reports_success_as_zero(
    rehearsal: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """命令行成功路径退出码为 0，并输出沙箱路径。"""
    assert rehearsal.main(["--axis", "6", "--device-type", "6"]) == 0
    output = capsys.readouterr().out
    assert "exit_code: 0" in output
    assert "run_file_exists: True" in output
