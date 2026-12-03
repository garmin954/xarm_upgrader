"""Application-layer request/session models."""

from __future__ import annotations

from dataclasses import dataclass

from xarm_upgrader.config.models import AppConfig


@dataclass(frozen=True, slots=True)
class BatchRequest:
    """A validated set of targets and the configuration for this run."""

    ips: tuple[str, ...]
    config: AppConfig
