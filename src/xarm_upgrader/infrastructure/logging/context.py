"""日志上下文字段与设备级 logger 适配器。"""

from __future__ import annotations

import logging
from collections.abc import MutableMapping
from typing import Any


class LogContextFilter(logging.Filter):
    """确保每条记录都有格式化器需要的 IP 与模块字段。"""

    def filter(self, record: logging.LogRecord) -> bool:
        if "ip" not in record.__dict__:
            record.__dict__["ip"] = "-"
        if "upgrade_module" not in record.__dict__:
            record.__dict__["upgrade_module"] = "-"
        return True


class DeviceLoggerAdapter(logging.LoggerAdapter):
    """在不使用全局状态的前提下，为消息附加控制器 IP 与模块。"""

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
    """返回携带 IP 与模块上下文字段的 logger 适配器。"""
    return DeviceLoggerAdapter(
        logger,
        {"ip": ip, "upgrade_module": upgrade_module},
    )
