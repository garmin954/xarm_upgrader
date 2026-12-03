"""Log context fields and device-scoped logger adapters."""

from __future__ import annotations

import logging
from collections.abc import MutableMapping
from typing import Any


class LogContextFilter(logging.Filter):
    """Ensure every record has IP and module fields used by the formatter."""

    def filter(self, record: logging.LogRecord) -> bool:
        if "ip" not in record.__dict__:
            record.__dict__["ip"] = "-"
        if "upgrade_module" not in record.__dict__:
            record.__dict__["upgrade_module"] = "-"
        return True


class DeviceLoggerAdapter(logging.LoggerAdapter):
    """Attach the controller IP and module to messages without global state."""

    def process(
        self,
        msg: Any,
        kwargs: MutableMapping[str, Any],
    ) -> tuple[Any, MutableMapping[str, Any]]:
        extra = dict(self.extra or {})
        supplied = kwargs.get("extra")
        if isinstance(supplied, dict):
            extra.update(supplied)
        kwargs["extra"] = extra
        return msg, kwargs


def device_logger(
    logger: logging.Logger,
    *,
    ip: str,
    upgrade_module: str = "-",
) -> DeviceLoggerAdapter:
    """Return a logger adapter carrying the documented context fields."""
    return DeviceLoggerAdapter(
        logger,
        {"ip": ip, "upgrade_module": upgrade_module},
    )
