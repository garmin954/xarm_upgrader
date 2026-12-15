"""``scripts/hardware_corrupt_package.py`` 的离线测试。

全部使用临时坏包副本：不连接设备、不写真实发布包、不执行 sudo。
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from tests.support import FIRMWARE_PACKAGE, write_firmware_package
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.exceptions import UpgradeError

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "hardware_corrupt_package.py"


def _load_script() -> types.ModuleType:
    """按文件路径加载诊断脚本，避免 scripts 变成包。"""
    spec = importlib.util.spec_from_file_location("h30_probe", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["h30_probe"] = module
    spec.loader.exec_module(module)
    return module


h30 = _load_script()


def _valid_case(tmp_path: Path, name: str) -> tuple[Path, Path, Any, str]:
    """构造一个只启用固件、含真实结构小包的临时配置。"""
    root = tmp_path / name
    package = root / FIRMWARE_PACKAGE
    write_firmware_package(package)
    original_sha = h30.sha256_of(package)
    config_path = h30.write_config(root, version="2.8.2")
    return root, package, load_config(config_path), original_sha


def test_truncated_package_is_rejected_by_local_preflight(tmp_path: Path) -> None:
    """H30 用例 1：截断归档必须在本地预检失败。"""
    _root, package, config, _sha = _valid_case(tmp_path, "truncated")
    h30.write_truncated_package(package, package)

    result = h30.local_validation(config)

    assert result["passed"] is False
    assert result["error"]["code"] == ErrorCode.RESOURCE_INVALID.value


def test_truncated_package_is_blocked_before_any_connection(tmp_path: Path) -> None:
    """H30 用例 1：XarmUpgrader.run 必须在 SpyFactory 记录连接前抛资源错误。"""
    _root, package, config, _sha = _valid_case(tmp_path, "blocked")
    h30.write_truncated_package(package, package)

    outcome = h30.run_upgrade_with_spy(config, "192.168.1.76")

    assert outcome["raised"]["code"] == ErrorCode.RESOURCE_INVALID.value
    assert outcome["open_calls"] == 0


def test_modified_package_changes_sha_but_passes_local_checks(tmp_path: Path) -> None:
    """H30 记录项：重新打包会改变 SHA，但生产工具也没有 SHA 防篡改校验。"""
    _root, package, config, original_sha = _valid_case(tmp_path, "flipped")
    h30.write_modified_package(package, package)
    modified_sha = h30.sha256_of(package)

    result = h30.local_validation(config)

    assert modified_sha != original_sha
    assert result["passed"] is True, "生产工具没有 SHA 防篡改校验；此处只记录行为"


def test_modified_package_is_accepted_by_resolver(tmp_path: Path) -> None:
    """结构合法但内容被改动的包仍会被生产解析器接受。"""
    root, package, _config, original_sha = _valid_case(tmp_path, "resolver")
    h30.write_modified_package(package, package)

    resolved = h30.resolve_firmware(root / "packages", version="2.8.2", axis=7, device_type=7)

    assert resolved["accepted"] is True
    assert resolved["sha256"] != original_sha


def test_modified_package_would_connect(tmp_path: Path) -> None:
    """本地预检通过后，XarmUpgrader.run 会尝试连接设备——探针必须阻止真实连接。"""
    _root, package, config, _sha = _valid_case(tmp_path, "connect")
    h30.write_modified_package(package, package)

    outcome = h30.run_upgrade_with_spy(config, "192.168.1.76")

    assert outcome["raised"] is None, "连接失败由 SpyFactory 以批次失败返回"
    assert outcome["open_calls"] == 1, "说明工具会进入连接阶段"


def test_evaluate_result_accepts_corrupt_block_before_connect() -> None:
    """H30 判据：截断坏包在连接前被本地预检阻断即通过。"""
    checks = h30.evaluate_result(
        corrupt_validation={
            "passed": False,
            "error": {"code": ErrorCode.RESOURCE_INVALID.value, "message": "bad"},
        },
        corrupt_cli={"exit_code": 2, "has_resource_invalid": True},
        corrupt_run={
            "raised": {"code": ErrorCode.RESOURCE_INVALID.value, "message": "bad"},
            "open_calls": 0,
        },
    )

    assert checks["corrupt_archive_blocked"] is True
    assert checks["corrupt_cli_blocks"] is True
    assert checks["corrupt_blocked_before_connect"] is True
    assert checks["succeeded"] is True


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("corrupt_validation", {"passed": True}),
        ("corrupt_cli", {"exit_code": 1, "has_resource_invalid": False}),
        ("corrupt_run", {"raised": None, "open_calls": 1}),
    ],
)
def test_evaluate_result_rejects_each_failure(field: str, value: Any) -> None:
    kwargs: dict[str, Any] = {
        "corrupt_validation": {
            "passed": False,
            "error": {"code": ErrorCode.RESOURCE_INVALID.value, "message": "bad"},
        },
        "corrupt_cli": {"exit_code": 2, "has_resource_invalid": True},
        "corrupt_run": {
            "raised": {"code": ErrorCode.RESOURCE_INVALID.value, "message": "bad"},
            "open_calls": 0,
        },
    }
    kwargs[field] = value

    assert h30.evaluate_result(**kwargs)["succeeded"] is False


def test_probe_requires_explicit_flag(tmp_path: Path) -> None:
    """未显式授权时 main 必须拒绝执行。"""
    exit_code = h30.main(
        [
            "--ip",
            "192.168.1.76",
            "--package",
            str(tmp_path / "missing.tar.gz"),
        ]
    )

    assert exit_code == 2


def test_probe_rejects_missing_package(tmp_path: Path) -> None:
    """包不存在时直接拒绝，不构造临时目录。"""
    with pytest.raises(UpgradeError, match="package does not exist"):
        h30.probe(
            "192.168.1.76",
            package_path=tmp_path / "missing.tar.gz",
            version="2.8.2",
            axis=6,
            device_type=6,
        )
