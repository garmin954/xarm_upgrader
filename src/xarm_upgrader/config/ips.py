"""IP file parsing and target selection."""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Sequence
from pathlib import Path

from xarm_upgrader.domain.exceptions import ConfigurationError


def normalize_ip(value: str) -> str:
    """Validate one IPv4 address and return its canonical text form."""
    try:
        return str(ipaddress.IPv4Address(value.strip()))
    except ValueError as exc:
        raise ConfigurationError(
            f"invalid IPv4 address: {value!r}",
            stage="targets",
            cause=exc,
        ) from exc


def normalize_ips(values: Iterable[str]) -> tuple[str, ...]:
    """Normalize and de-duplicate IPs while preserving first-seen order."""
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = normalize_ip(value)
        if normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return tuple(result)


def parse_ip_file(path: Path) -> tuple[str, ...]:
    """Read IPv4 targets from ``path``.

    Blank lines and lines starting with ``#`` are ignored. Any malformed line
    is a configuration error; IPs are never silently skipped.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise ConfigurationError(
            f"IP file not found: {path}",
            stage="targets",
            cause=exc,
        ) from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigurationError(
            f"cannot read IP file {path}: {exc}",
            stage="targets",
            cause=exc,
        ) from exc
    values: list[str] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            values.append(normalize_ip(stripped))
        except ConfigurationError as exc:
            raise ConfigurationError(
                f"invalid IP on line {line_number} of {path}: {stripped!r}",
                stage="targets",
                cause=exc,
            ) from exc
    return normalize_ips(values)


def select_target_ips(explicit_ips: Sequence[str] | None, ip_file: Path) -> tuple[str, ...]:
    """Apply the documented ``--ip`` over ``--ip-file`` precedence."""
    if explicit_ips is not None:
        normalized = normalize_ips(explicit_ips)
        if not normalized:
            raise ConfigurationError(
                "no target IP was provided",
                stage="targets",
            )
        return normalized
    return parse_ip_file(ip_file)
