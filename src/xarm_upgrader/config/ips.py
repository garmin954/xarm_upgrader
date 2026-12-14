"""IP 文件解析与目标选择。

任何格式错误的行都视为配置错误，不静默跳过。
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Sequence
from pathlib import Path

from xarm_upgrader.domain.exceptions import ConfigurationError


def normalize_ip(value: str) -> str:
    """校验单个 IPv4 地址并返回规范文本形式。"""
    try:
        return str(ipaddress.IPv4Address(value.strip()))
    except ValueError as exc:
        raise ConfigurationError(
            f"invalid IPv4 address: {value!r}",
            stage="targets",
            cause=exc,
        ) from exc


def normalize_ips(values: Iterable[str]) -> tuple[str, ...]:
    """规范化 IP 并去重，保留首次出现的顺序。"""
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = normalize_ip(value)
        if normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return tuple(result)


def parse_ip_file(path: Path) -> tuple[str, ...]:
    """读取 ``path`` 中的 IPv4 目标。

    忽略空行和以 ``#`` 开头的行；任何格式错误的行都报配置错误，绝不静默跳过 IP。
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
    """按 ``--ip`` 优先于 ``--ip-file`` 的规则选择目标。"""
    if explicit_ips is not None:
        normalized = normalize_ips(explicit_ips)
        if not normalized:
            raise ConfigurationError(
                "no target IP was provided",
                stage="targets",
            )
        return normalized
    return parse_ip_file(ip_file)
