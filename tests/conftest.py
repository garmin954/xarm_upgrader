"""Shared fixtures for configuration, resources, and logging cleanup."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.support import BASE_CONFIG, PACKAGE_FILES
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.infrastructure.logging import get_logger


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    path = tmp_path / "upgrade_config.ini"
    path.write_text(BASE_CONFIG, encoding="utf-8")
    return path


@pytest.fixture
def resource_tree(tmp_path: Path) -> Path:
    for relative in PACKAGE_FILES:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    (tmp_path / "ips.txt").write_text("192.168.1.101\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
def app_config(config_file: Path) -> AppConfig:
    return load_config(config_file)


@pytest.fixture(autouse=True)
def _close_logging(tmp_path: Path) -> Iterator[None]:
    del tmp_path
    yield
    logger = get_logger()
    for handler in tuple(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
