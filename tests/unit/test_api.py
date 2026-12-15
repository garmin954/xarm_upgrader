"""Public API target-resolution tests.

Phase 5 起 ``run_upgrade`` 会真正执行批次，因此这里用一个记录型
``BatchManager`` 替换真实实现：本文件只验证"IP 参数如何解析并交给批次"，
不验证设备流程（见 ``test_batch_manager.py`` / ``test_upgrade_orchestrator.py``）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.support import BASE_CONFIG, FIRMWARE_PACKAGE, write_firmware_package
from xarm_upgrader.api import (
    get_config_items,
    get_current_versions,
    get_target_versions,
    reboot_controllers,
    run_upgrade,
    set_config_item,
    set_config_items,
)
from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.application.current_versions_command import CurrentVersionsResult
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.reboot_command import RebootCommandResult
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.exceptions import ConfigurationError, ResourceValidationError
from xarm_upgrader.domain.models.results import BatchResult


class RecordingManager:
    """记录传给 ``run`` 的请求与取消令牌，返回一个空批次。"""

    def __init__(self) -> None:
        self.requests: list[BatchRequest] = []
        self.cancellations: list[object] = []
        self.factories: list[object] = []

    def run(self, request: BatchRequest, *, cancellation=None) -> BatchResult:
        self.requests.append(request)
        self.cancellations.append(cancellation)
        return BatchResult(devices=())


@pytest.fixture
def manager(monkeypatch: pytest.MonkeyPatch) -> RecordingManager:
    recording = RecordingManager()

    def build(factory=None, *, reporter=None):
        del reporter
        recording.factories.append(factory)
        return recording

    monkeypatch.setattr("xarm_upgrader.api.build_batch_manager", build)
    return recording


def test_api_passes_the_selected_targets_to_the_batch(
    app_config: AppConfig,
    resource_tree: Path,
    manager: RecordingManager,
) -> None:
    del resource_tree
    result = run_upgrade(config=app_config)

    assert result.devices == ()
    assert manager.requests[0].ips == ("192.168.1.101",)


def test_explicit_string_ip_is_accepted(
    app_config: AppConfig,
    resource_tree: Path,
    manager: RecordingManager,
) -> None:
    del resource_tree
    run_upgrade("192.168.1.50", config=app_config)
    assert manager.requests[0].ips == ("192.168.1.50",)


def test_invalid_ip_fails_before_batch(
    app_config: AppConfig,
    manager: RecordingManager,
) -> None:
    with pytest.raises(ConfigurationError):
        run_upgrade(["not-an-ip"], config=app_config)
    assert manager.requests == []


def test_empty_ip_file_fails_before_batch(
    app_config: AppConfig,
    manager: RecordingManager,
    tmp_path: Path,
) -> None:
    empty = tmp_path / "empty-ips.txt"
    empty.write_text("# no addresses\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        run_upgrade(ip_file=empty, config=app_config)
    assert manager.requests == []


def test_explicit_ip_overrides_empty_file(
    app_config: AppConfig,
    resource_tree: Path,
    manager: RecordingManager,
    tmp_path: Path,
) -> None:
    del resource_tree
    empty = tmp_path / "empty-ips.txt"
    empty.write_text("# no addresses\n", encoding="utf-8")

    run_upgrade(["192.168.1.60"], ip_file=empty, config=app_config)

    assert manager.requests[0].ips == ("192.168.1.60",)


def test_api_forwards_the_cancellation_token(
    app_config: AppConfig,
    resource_tree: Path,
    manager: RecordingManager,
) -> None:
    del resource_tree
    token = CancellationToken()

    run_upgrade("192.168.1.50", config=app_config, cancellation=token)

    assert manager.cancellations == [token]


def test_api_forwards_the_injected_factory(
    app_config: AppConfig,
    resource_tree: Path,
    manager: RecordingManager,
) -> None:
    """测试台注入的会话工厂必须原样传给批次管理器。"""
    del resource_tree
    marker = object()

    run_upgrade("192.168.1.50", config=app_config, factory=marker)  # type: ignore[arg-type]

    assert manager.factories == [marker]


def test_reboot_api_passes_targets_to_the_command(
    app_config: AppConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """主动重启复用同一套目标解析，但走独立的命令实现。"""
    recorded: dict[str, object] = {}

    class Command:
        def __init__(self, factory=None, *, reporter=None):
            del reporter
            recorded["factory"] = factory

        def run(self, ips, config, *, cancellation=None):
            del cancellation
            recorded["ips"] = ips
            recorded["config"] = config
            return RebootCommandResult(devices=())

    monkeypatch.setattr("xarm_upgrader.api.RebootCommand", Command)

    result = reboot_controllers("192.168.1.50", config=app_config)

    assert result.devices == ()
    assert recorded["ips"] == ("192.168.1.50",)
    assert recorded["config"] is app_config


def test_reboot_api_requires_explicit_targets(app_config: AppConfig) -> None:
    with pytest.raises(ConfigurationError):
        reboot_controllers(config=app_config)


def test_reboot_api_rejects_an_empty_target_list(
    app_config: AppConfig,
    tmp_path: Path,
) -> None:
    empty = tmp_path / "empty-ips.txt"
    empty.write_text("# no addresses\n", encoding="utf-8")

    with pytest.raises(ConfigurationError):
        reboot_controllers(ip_file=empty, config=app_config)


def test_corrupt_package_blocks_the_batch_before_any_device(
    tmp_path: Path,
    manager: RecordingManager,
) -> None:
    """H30：坏包必须在本地预检阻断，不能先连接设备再报错。"""
    package = tmp_path / FIRMWARE_PACKAGE
    write_firmware_package(package)
    package.write_bytes(package.read_bytes()[:128])  # 截断成不可读归档
    config_path = tmp_path / "upgrade_config.ini"
    config_path.write_text(BASE_CONFIG, encoding="utf-8")

    with pytest.raises(ResourceValidationError) as caught:
        run_upgrade("192.168.1.50", config_path=config_path)

    assert caught.value.code is ErrorCode.RESOURCE_INVALID
    assert manager.requests == [], "本地预检失败时不得创建批次或连接设备"


def test_get_current_versions_requires_explicit_targets(app_config: AppConfig) -> None:
    with pytest.raises(ConfigurationError):
        get_current_versions(config=app_config)


def test_get_current_versions_forwards_options_to_command(
    app_config: AppConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: dict[str, object] = {}

    class Command:
        def __init__(self, factory=None, *, reporter=None):
            recorded["factory"] = factory
            recorded["reporter"] = reporter

        def run(
            self,
            ips,
            config,
            *,
            allow_temporary_enable=False,
            cancellation=None,
        ):
            recorded["ips"] = ips
            recorded["config"] = config
            recorded["allow_temporary_enable"] = allow_temporary_enable
            recorded["cancellation"] = cancellation
            return CurrentVersionsResult(devices=())

    monkeypatch.setattr("xarm_upgrader.api.CurrentVersionsCommand", Command)
    token = CancellationToken()
    marker = object()

    result = get_current_versions(
        "192.168.1.50",
        config=app_config,
        allow_temporary_enable=True,
        cancellation=token,
        factory=marker,  # type: ignore[arg-type]
    )

    assert result.devices == ()
    assert recorded["ips"] == ("192.168.1.50",)
    assert recorded["config"] is app_config
    assert recorded["allow_temporary_enable"] is True
    assert recorded["cancellation"] is token
    assert recorded["factory"] is marker


def test_config_helpers_are_public_and_work_from_package_root(
    tmp_path: Path,
) -> None:
    import xarm_upgrader

    path = tmp_path / "upgrade_config.ini"
    path.write_text(BASE_CONFIG, encoding="utf-8")

    assert xarm_upgrader.get_config_items(path)["common"]["retry"] == "1"
    assert xarm_upgrader.get_target_versions(path)["firmware"] == "2.8.2"
    assert (
        xarm_upgrader.set_config_item("common", "retry", "2", config_path=path)["common"]["retry"]
        == "2"
    )
    updated = xarm_upgrader.set_config_items(
        {"common": {"retry": "1"}},
        config_path=path,
    )
    assert updated["common"]["retry"] == "1"
    assert get_config_items(path)["common"]["retry"] == "1"
    assert get_target_versions(path)["pwr"] == "5.6.11"
    assert set_config_item("common", "retry", "0", config_path=path)["common"]["retry"] == "0"
    assert set_config_items({"common": {"retry": "1"}}, config_path=path)["common"]["retry"] == "1"
