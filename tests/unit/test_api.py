"""Public API target-resolution tests.

Phase 5 起 ``run_upgrade`` 会真正执行批次，因此这里用一个记录型
``BatchManager`` 替换真实实现：本文件只验证"IP 参数如何解析并交给批次"，
不验证设备流程（见 ``test_batch_manager.py`` / ``test_upgrade_orchestrator.py``）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from xarm_upgrader.api import run_upgrade
from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.exceptions import ConfigurationError
from xarm_upgrader.domain.models.results import BatchResult


class RecordingManager:
    """记录传给 ``run`` 的请求与取消令牌，返回一个空批次。"""

    def __init__(self) -> None:
        self.requests: list[BatchRequest] = []
        self.cancellations: list[object] = []

    def run(self, request: BatchRequest, *, cancellation=None) -> BatchResult:
        self.requests.append(request)
        self.cancellations.append(cancellation)
        return BatchResult(devices=())


@pytest.fixture
def manager(monkeypatch: pytest.MonkeyPatch) -> RecordingManager:
    recording = RecordingManager()
    monkeypatch.setattr("xarm_upgrader.api._build_batch_manager", lambda: recording)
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
    manager: RecordingManager,
) -> None:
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
    manager: RecordingManager,
    tmp_path: Path,
) -> None:
    empty = tmp_path / "empty-ips.txt"
    empty.write_text("# no addresses\n", encoding="utf-8")

    run_upgrade(["192.168.1.60"], ip_file=empty, config=app_config)

    assert manager.requests[0].ips == ("192.168.1.60",)


def test_api_forwards_the_cancellation_token(
    app_config: AppConfig,
    manager: RecordingManager,
) -> None:
    token = CancellationToken()

    run_upgrade("192.168.1.50", config=app_config, cancellation=token)

    assert manager.cancellations == [token]
