"""配置项的读取、事务式修改与严格校验。

写入前始终用同一套 ``load_config_text`` 校验完整配置；校验失败时原文件
保持不变。已有注释和未修改行保留，文件通过同目录临时文件原子替换。
"""

from __future__ import annotations

import configparser
import os
import re
import tempfile
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config, load_config_text
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.exceptions import ConfigurationError

ConfigValue = str | int | float | bool | Path
ConfigSections = dict[str, dict[str, str]]

_SECTION_LINE = re.compile(r"^\s*\[(?P<name>[^\]]+)\]\s*$")
_KEY_LINE = re.compile(r"^(?P<indent>\s*)(?P<key>[^=:#]+?)(?P<sep>\s*[=:]\s*)(?P<value>.*)$")


def get_config_items(
    config_path: str | Path = DEFAULT_CONFIG_PATH,
    *,
    project_root: str | Path | None = None,
) -> ConfigSections:
    """返回配置文件中各 section 的原始字符串项，返回前先完整校验。"""
    config = load_config(config_path, project_root=project_root)
    return _read_sections(config.config_path)


def get_target_versions(
    config_path: str | Path = DEFAULT_CONFIG_PATH,
    *,
    project_root: str | Path | None = None,
) -> dict[str, str]:
    """返回配置 ``[Versions]`` 中按模块名索引的待升级版本。"""
    config = load_config(config_path, project_root=project_root)
    return config.target_versions()


def set_config_item(
    section: str,
    key: str,
    value: ConfigValue,
    *,
    config_path: str | Path = DEFAULT_CONFIG_PATH,
    project_root: str | Path | None = None,
) -> ConfigSections:
    """修改或新增一个配置项；原子写入并返回修改后的全部配置项。"""
    return set_config_items(
        {section: {key: value}},
        config_path=config_path,
        project_root=project_root,
    )


def set_config_items(
    updates: Mapping[str, Mapping[str, ConfigValue]],
    *,
    config_path: str | Path = DEFAULT_CONFIG_PATH,
    project_root: str | Path | None = None,
) -> ConfigSections:
    """事务式修改多个配置项：全部校验通过后才写回原文件。"""
    sections, _config = apply_config_updates(
        updates,
        config_path=config_path,
        project_root=project_root,
    )
    return sections


def apply_config_updates(
    updates: Mapping[str, Mapping[str, ConfigValue]],
    *,
    config_path: str | Path = DEFAULT_CONFIG_PATH,
    project_root: str | Path | None = None,
) -> tuple[ConfigSections, AppConfig]:
    """事务式写回配置，并返回写后配置项与对应的已校验快照。"""
    config = load_config(config_path, project_root=project_root)
    normalized = _normalize_updates(updates)
    path = config.config_path
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ConfigurationError(
            f"cannot read configuration file {path}: {exc}",
            stage="configuration",
            cause=exc,
        ) from exc
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ConfigurationError(
            f"cannot decode configuration file {path}: {exc}",
            stage="configuration",
            cause=exc,
        ) from exc

    updated = _apply_updates(text, normalized)
    # 校验整个修改后的文件；失败时异常向上抛出，原文件尚未改动。
    validated = load_config_text(updated, source=path, project_root=config.root)
    snapshot = replace(validated, file_backed=True)
    _atomic_write(path, updated, bom=has_bom)
    return _read_sections(path), snapshot


def _read_sections(path: Path) -> ConfigSections:
    """读取并返回 section 顺序与原始字符串值。"""
    parser = configparser.ConfigParser(interpolation=None, strict=True)
    try:
        parser.read(path, encoding="utf-8-sig")
    except (configparser.Error, OSError, UnicodeDecodeError) as exc:
        raise ConfigurationError(
            f"cannot read configuration file {path}: {exc}",
            stage="configuration",
            cause=exc,
        ) from exc
    return {section: dict(parser.items(section)) for section in parser.sections()}


def _normalize_updates(
    updates: Mapping[str, Mapping[str, ConfigValue]],
) -> dict[str, dict[str, str]]:
    """校验 section/key 名称并统一把配置值转成字符串。"""
    if not isinstance(updates, Mapping):
        raise ConfigurationError(
            "config updates must be a mapping of section -> key -> value",
            stage="configuration",
        )
    result: dict[str, dict[str, str]] = {}
    for section, items in updates.items():
        _validate_name(section, what="section")
        if not isinstance(items, Mapping):
            raise ConfigurationError(
                f"config updates for section {section!r} must be a mapping",
                stage="configuration",
            )
        target: dict[str, str] = {}
        for key, value in items.items():
            _validate_name(key, what="key")
            target[key] = _format_value(section, key, value)
        result[section] = target
    return result


def _validate_name(value: object, *, what: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(
            f"configuration {what} must be a non-empty string: {value!r}",
            stage="configuration",
        )
    if any(char in value for char in "\r\n[]="):
        raise ConfigurationError(
            f"configuration {what} contains forbidden characters: {value!r}",
            stage="configuration",
        )


def _format_value(section: str, key: str, value: object) -> str:
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, (str, int, float, Path)):
        text = str(value)
    else:
        raise ConfigurationError(
            f"configuration value for {section}.{key} must be a string, "
            f"number, boolean or path, got {type(value).__name__}",
            stage="configuration",
        )
    if "\r" in text or "\n" in text:
        raise ConfigurationError(
            f"configuration value for {section}.{key} must be a single line",
            stage="configuration",
        )
    return text


def _apply_updates(text: str, updates: Mapping[str, Mapping[str, str]]) -> str:
    """在不破坏注释的前提下逐项修改 INI 文本。"""
    default_newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    for section, items in updates.items():
        for key, value in items.items():
            lines = _set_line(lines, section, key, value, default_newline)
    return "".join(lines)


def _set_line(
    lines: list[str],
    section: str,
    key: str,
    value: str,
    default_newline: str,
) -> list[str]:
    header_idx, end_idx = _find_section(lines, section)
    if header_idx is not None:
        for index in range(header_idx + 1, end_idx):
            body, ending = _split_ending(lines[index])
            match = _KEY_LINE.match(body)
            if match is None or body.strip().startswith((";", "#")):
                continue
            if match.group("key").strip().lower() == key.strip().lower():
                replacement = (
                    f"{match.group('indent')}{match.group('key')}{match.group('sep')}{value}"
                )
                lines[index] = replacement + (ending or default_newline)
                return lines
        insert_at = end_idx
        while insert_at > header_idx + 1 and not lines[insert_at - 1].strip():
            insert_at -= 1
        if insert_at > 0 and not lines[insert_at - 1].endswith(("\n", "\r")):
            lines[insert_at - 1] += default_newline
        lines.insert(insert_at, f"{key} = {value}{default_newline}")
        return lines

    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += default_newline
    if lines and lines[-1].strip():
        lines.append(default_newline)
    lines.append(f"[{section}]{default_newline}")
    lines.append(f"{key} = {value}{default_newline}")
    return lines


def _find_section(lines: list[str], section: str) -> tuple[int | None, int]:
    """返回指定 section 的标题行索引与下一个 section 的起始索引。"""
    header_idx: int | None = None
    for index, line in enumerate(lines):
        body, _ = _split_ending(line)
        match = _SECTION_LINE.match(body)
        if match is None:
            continue
        name = match.group("name").strip()
        if header_idx is None:
            if name == section:
                header_idx = index
        else:
            return header_idx, index
    if header_idx is not None:
        return header_idx, len(lines)
    return None, len(lines)


def _split_ending(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n"):
        return line[:-1], "\n"
    if line.endswith("\r"):
        return line[:-1], "\r"
    return line, ""


def _atomic_write(path: Path, text: str, *, bom: bool) -> None:
    """通过同目录临时文件原子替换配置文件，保留原文件权限位。"""
    directory = path.parent
    temp_path: Path | None = None
    try:
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=str(directory),
        )
        temp_path = Path(temp_name)
        with os.fdopen(fd, "wb") as handle:
            payload = text.encode("utf-8")
            if bom:
                payload = b"\xef\xbb\xbf" + payload
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists():
            os.chmod(temp_path, path.stat().st_mode)
        os.replace(temp_path, path)
    except OSError as exc:
        if temp_path is not None:
            with suppress(OSError):
                temp_path.unlink()
        raise ConfigurationError(
            f"cannot write configuration file {path}: {exc}",
            stage="configuration",
            cause=exc,
        ) from exc


__all__ = [
    "ConfigSections",
    "ConfigValue",
    "apply_config_updates",
    "get_config_items",
    "get_target_versions",
    "set_config_item",
    "set_config_items",
]
