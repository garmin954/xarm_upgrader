"""Secret redaction for log records and exception text."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any

REDACTED = "***"

_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key)\b"
    r"(\s*[=:]\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_SECRET_FLAG = re.compile(r"(?i)(--(?:password|passwd|pwd|token|secret)\s+)(\S+)")
_AUTHORIZATION = re.compile(r"(?i)(authorization\s*:\s*(?:bearer|basic)\s+)\S+")
_URL_CREDENTIALS = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://[^/\s:@]+:)([^@\s]+)(@)")
_ECHO_TO_SUDO = re.compile(r"(?i)(\becho\s+)([\"'])(.*?)(\2)(\s*\|\s*sudo\b)")
_SECRET_KEY = re.compile(r"(?i)^(password|passwd|pwd|token|secret|api[_-]?key|private_key)$")
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)


def redact_text(text: str) -> str:
    """Return ``text`` with common credential forms replaced by ``***``."""
    redacted = _PRIVATE_KEY.sub("[REDACTED PRIVATE KEY]", text)
    redacted = _SECRET_ASSIGNMENT.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", redacted)
    redacted = _SECRET_FLAG.sub(lambda m: f"{m.group(1)}{REDACTED}", redacted)
    redacted = _AUTHORIZATION.sub(lambda m: f"{m.group(1)}{REDACTED}", redacted)
    redacted = _URL_CREDENTIALS.sub(lambda m: f"{m.group(1)}{REDACTED}{m.group(3)}", redacted)
    return _ECHO_TO_SUDO.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}{m.group(4)}{m.group(5)}",
        redacted,
    )


def _redact_value(value: object) -> object:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, tuple):
        return tuple(_redact_value(item) for item in value)
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, Mapping):
        return {key: _redact_value(item) for key, item in value.items()}
    return value


class RedactingFilter(logging.Filter):
    """Render and sanitise each record before handlers format it.

    Formatting the message here prevents placeholder corruption when a secret
    appears next to ``%s``. The record is then already rendered, so ``args`` is
    cleared. ``RedactingFormatter`` also sanitises the final line, including
    tracebacks.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except (TypeError, ValueError):
            message = f"{record.msg!r} {record.args!r}"
        record.msg = redact_text(message)
        record.args = ()
        if isinstance(record.exc_text, str):
            record.exc_text = redact_text(record.exc_text)
        return True


class RedactingFormatter(logging.Formatter):
    """Formatter that redacts the fully rendered line, including tracebacks."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record))


def redact_mapping(values: Mapping[str, Any]) -> dict[str, Any]:
    """Redact sensitive values by key and credential forms inside other values."""
    return {
        key: REDACTED if _SECRET_KEY.fullmatch(key) is not None else _redact_value(value)
        for key, value in values.items()
    }
