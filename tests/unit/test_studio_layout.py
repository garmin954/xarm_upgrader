"""Studio 远端布局与关键文件清单的一致性测试。

``script.py`` 是逐字移植的生产安装脚本，shell 内的路径无法参数化。这里用
测试固定脚本与 ``studio.layout`` 的一致性：只要某一侧单独改动，测试就会
失败，而不是等到真机安装或复检时才发现。
"""

from __future__ import annotations

from xarm_upgrader.upgrades.studio import layout
from xarm_upgrader.upgrades.studio.package import KEY_FILES as PACKAGE_KEY_FILES
from xarm_upgrader.upgrades.studio.script import INSTALL_SCRIPT


def test_package_reexports_the_layout_manifest() -> None:
    """包解析器与安装器必须使用同一份 KEY_FILES。"""
    assert PACKAGE_KEY_FILES is layout.KEY_FILES


def test_key_file_members_are_under_the_inner_prefix() -> None:
    for name, (relative, member) in layout.KEY_FILES.items():
        assert member == f"{layout.INNER_PREFIX}{relative}", name


def test_install_script_checks_every_manifest_path() -> None:
    """脚本里检查的四个关键文件必须与清单一致。"""
    for name, (relative, _) in layout.KEY_FILES.items():
        assert f"software/{relative}" in INSTALL_SCRIPT, name


def test_install_script_uses_the_shared_log_path() -> None:
    assert layout.REMOTE_LOG_PATH in INSTALL_SCRIPT


def test_remote_paths_share_the_expected_roots() -> None:
    expected_software = f"{layout.REMOTE_ROOT}/software"
    expected_backup = f"{layout.REMOTE_ROOT}/software-bak"
    expected_config = f"{layout.REMOTE_ROOT}/config/release_config.json"
    assert expected_software == layout.REMOTE_SOFTWARE_DIR
    assert expected_backup == layout.REMOTE_BACKUP_DIR
    assert expected_config == layout.REMOTE_RELEASE_CONFIG
    assert layout.REMOTE_SCRIPT_PATH.startswith("/home/uf/")
    assert layout.REMOTE_LOG_PATH.startswith("/home/uf/")
    assert layout.REMOTE_X86_DAEMON_SCRIPT == "/etc/local.d/xarmdaemon.start"
    assert layout.REMOTE_X86_DAEMON_TMP.startswith("/home/uf/")


def test_x86_daemon_script_uses_layout_software_path() -> None:
    from xarm_upgrader.upgrades.studio.installer import X86_DAEMON_START_SCRIPT

    assert f'"{layout.REMOTE_SOFTWARE_DIR}/studio"' in X86_DAEMON_START_SCRIPT
    assert f'"{layout.REMOTE_SOFTWARE_DIR}/xarmdaemon/xarmdaemon"' in X86_DAEMON_START_SCRIPT
