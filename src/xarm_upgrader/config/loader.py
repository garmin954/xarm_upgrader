"""``upgrade_config.ini`` 的严格加载与校验。

缺失、未知或格式错误的值都在任何设备 I/O 之前失败。
"""

from __future__ import annotations

import configparser
import math
from collections.abc import Iterable
from pathlib import Path

from xarm_upgrader.config.models import (
    AppConfig,
    CommonConfig,
    PathsConfig,
    SshConfig,
    VersionsConfig,
    make_targets,
)
from xarm_upgrader.domain.enums.device import ArmModel
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.exceptions import (
    ConfigurationError,
    ResourceValidationError,
    VersionParseError,
)
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.policies.identity import RECOGNIZED_ARM_MODELS
from xarm_upgrader.domain.policies.ordering import canonical_order
from xarm_upgrader.utils.paths import resolve_within

DEFAULT_CONFIG_PATH = "upgrade_config.ini"

_COMMON_KEYS = {
    "ip_file",
    "items",
    "reboot_wait_s",
    "connect_timeout_s",
    "command_timeout_s",
    "retry",
    "flash_retry",
    "log_dir",
    "allow_arm_models",
    "preflight_co0",
}
#: 必填键；``allow_arm_models`` 与 ``preflight_co0`` 是可选的安全例外。
_COMMON_REQUIRED_KEYS = _COMMON_KEYS - {"allow_arm_models", "preflight_co0"}
_PATHS_KEYS = {"package_root", "flash_tool_dir"}
_SSH_KEYS = {"port", "username"}
_SSH_FORBIDDEN_KEYS = {"password", "passwd", "pwd", "secret", "token", "private_key"}
_VERSION_KEYS: dict[UpgradeItemType, str] = {
    UpgradeItemType.FIRMWARE: "firmware_xarm",
    UpgradeItemType.STUDIO: "studio_xarm",
    UpgradeItemType.SERVO: "servo_1305",
    UpgradeItemType.END_IO: "end_io_1305",
    UpgradeItemType.SAFE: "safe_mini",
    UpgradeItemType.PWR: "pwr_mini",
}
_REQUIRED_SECTIONS = frozenset({"common", "Paths", "Versions"})
_ALLOWED_SECTIONS = _REQUIRED_SECTIONS | {"ssh"}


def load_config(
    path: str | Path = DEFAULT_CONFIG_PATH,
    *,
    project_root: str | Path | None = None,
) -> AppConfig:
    """加载并完整校验配置文件。

    文件内路径相对项目根目录，未指定时默认是配置文件所在目录。缺失、未知、
    重复或格式错误的值在任何设备 I/O 之前失败。
    """
    config_path, root = _resolve_config_paths(path, project_root)
    if not config_path.is_file():
        raise ConfigurationError(
            f"configuration file not found: {config_path}",
            stage="configuration",
        )
    parser = configparser.ConfigParser(interpolation=None, strict=True)
    try:
        read_files = parser.read(config_path, encoding="utf-8-sig")
    except (configparser.Error, OSError, UnicodeDecodeError) as exc:
        raise ConfigurationError(
            f"cannot read configuration file {config_path}: {exc}",
            stage="configuration",
            cause=exc,
        ) from exc
    if not read_files:
        raise ConfigurationError(
            f"configuration file is empty or unreadable: {config_path}",
            stage="configuration",
        )
    return _build_config(parser, config_path=config_path, root=root, file_backed=True)


def load_config_text(
    text: str,
    *,
    source: str | Path = "<inline>",
    project_root: str | Path | None = None,
) -> AppConfig:
    """从内联 INI 文本加载并完整校验配置。

    ``source`` 只用于报告；路径仍相对 ``project_root`` 解析，缺省为当前目录。
    """
    root = (
        Path.cwd().resolve(strict=False)
        if project_root is None
        else Path(project_root).resolve(strict=False)
    )
    parser = configparser.ConfigParser(interpolation=None, strict=True)
    try:
        parser.read_string(text)
    except configparser.Error as exc:
        raise ConfigurationError(
            f"cannot parse inline configuration: {exc}",
            stage="configuration",
            cause=exc,
        ) from exc
    return _build_config(parser, config_path=Path(source), root=root, file_backed=False)


def _build_config(
    parser: configparser.ConfigParser,
    *,
    config_path: Path,
    root: Path,
    file_backed: bool,
) -> AppConfig:
    if parser.defaults():
        raise ConfigurationError(
            "the [DEFAULT] section is not allowed; use the documented sections",
            stage="configuration",
        )
    _validate_sections(parser)
    common = _load_common(parser, root)
    paths = _load_paths(parser, root)
    ssh = _load_ssh(parser)
    versions = _load_versions(parser, common.enabled_items)
    return AppConfig(
        root=root,
        config_path=config_path,
        common=common,
        paths=paths,
        ssh=ssh,
        versions=versions,
        file_backed=file_backed,
    )


def _resolve_config_paths(path: str | Path, project_root: str | Path | None) -> tuple[Path, Path]:
    candidate = Path(path)
    if project_root is None:
        root = Path.cwd().resolve(strict=False)
    else:
        root = Path(project_root).resolve(strict=False)
    if candidate.is_absolute():
        config_path = candidate.resolve(strict=False)
        if project_root is None:
            root = config_path.parent
    else:
        config_path = (root / candidate).resolve(strict=False)
    return config_path, root


def _validate_sections(parser: configparser.ConfigParser) -> None:
    sections = set(parser.sections())
    missing = sorted(_REQUIRED_SECTIONS - sections)
    unknown = sorted(sections - _ALLOWED_SECTIONS)
    if missing:
        raise ConfigurationError(
            f"missing required configuration sections: {', '.join(missing)}",
            stage="configuration",
        )
    if unknown:
        raise ConfigurationError(
            f"unknown configuration sections: {', '.join(unknown)}",
            stage="configuration",
        )


def _validate_keys(
    parser: configparser.ConfigParser,
    section: str,
    required: Iterable[str],
    allowed: Iterable[str],
) -> set[str]:
    present = set(parser[section].keys())
    missing = sorted(set(required) - present)
    unknown = sorted(present - set(allowed))
    if missing:
        raise ConfigurationError(
            f"[{section}] is missing required keys: {', '.join(missing)}",
            stage="configuration",
        )
    if unknown:
        raise ConfigurationError(
            f"[{section}] contains unknown keys: {', '.join(unknown)}",
            stage="configuration",
        )
    return present


def _load_common(parser: configparser.ConfigParser, root: Path) -> CommonConfig:
    _validate_keys(parser, "common", _COMMON_REQUIRED_KEYS, _COMMON_KEYS)
    section = parser["common"]
    enabled_items = _parse_items(section["items"])
    return CommonConfig(
        ip_file=_resolve_config_path(root, section["ip_file"], "common.ip_file"),
        enabled_items=enabled_items,
        reboot_wait_s=_parse_float(
            section["reboot_wait_s"], "common.reboot_wait_s", minimum=1.0, maximum=1800.0
        ),
        connect_timeout_s=_parse_float(
            section["connect_timeout_s"],
            "common.connect_timeout_s",
            minimum=0.1,
            maximum=120.0,
        ),
        command_timeout_s=_parse_float(
            section["command_timeout_s"],
            "common.command_timeout_s",
            minimum=0.1,
            maximum=600.0,
        ),
        retry=_parse_int(section["retry"], "common.retry", minimum=0, maximum=3),
        flash_retry=_parse_flash_retry(section["flash_retry"]),
        log_dir=_resolve_config_path(root, section["log_dir"], "common.log_dir"),
        allow_arm_models=parse_allow_arm_models(section.get("allow_arm_models", "")),
        preflight_co0=_parse_bool(section.get("preflight_co0", "false"), "common.preflight_co0"),
    )


def parse_allow_arm_models(values: str | Iterable[str]) -> frozenset[ArmModel]:
    """解析未来机型的显式例外列表（逗号分隔或可迭代值）。

    当前 XF1305/XI1305/XS1305 已正式支持，该设置不再影响这三种机型；
    它保留为未来 1305 机型的显式例外，只放宽 ``ensure_upgrade_supported``
    的机型门禁；SN、控制器、架构、版本和包校验仍然执行。默认空集合。
    """
    tokens = values.split(",") if isinstance(values, str) else list(values)
    models: set[ArmModel] = set()
    for token in tokens:
        cleaned = token.strip().upper()
        if not cleaned:
            continue
        try:
            model = ArmModel(cleaned)
        except ValueError as exc:
            allowed = ", ".join(sorted(item.value for item in RECOGNIZED_ARM_MODELS))
            raise ConfigurationError(
                f"unknown arm model {cleaned!r} in allow_arm_models; allowed: {allowed}",
                stage="configuration",
                cause=exc,
            ) from exc
        if model not in RECOGNIZED_ARM_MODELS:
            allowed = ", ".join(sorted(item.value for item in RECOGNIZED_ARM_MODELS))
            raise ConfigurationError(
                f"arm model {cleaned!r} is not supported in allow_arm_models; allowed: {allowed}",
                stage="configuration",
            )
        models.add(model)
    return frozenset(models)


def _load_paths(parser: configparser.ConfigParser, root: Path) -> PathsConfig:
    _validate_keys(parser, "Paths", _PATHS_KEYS, _PATHS_KEYS)
    section = parser["Paths"]
    return PathsConfig(
        package_root=_resolve_config_path(root, section["package_root"], "Paths.package_root"),
        flash_tool_dir=_resolve_config_path(
            root, section["flash_tool_dir"], "Paths.flash_tool_dir"
        ),
    )


def _load_ssh(parser: configparser.ConfigParser) -> SshConfig:
    if "ssh" not in parser.sections():
        return SshConfig()
    present = set(parser["ssh"].keys())
    forbidden = sorted(present & _SSH_FORBIDDEN_KEYS)
    if forbidden:
        raise ConfigurationError(
            "SSH credentials must not be stored in the configuration file; "
            f"remove: {', '.join(forbidden)}",
            stage="configuration",
        )
    _validate_keys(parser, "ssh", (), _SSH_KEYS)
    section = parser["ssh"]
    port = _parse_int(section.get("port", "22"), "ssh.port", minimum=1, maximum=65535)
    username = section.get("username", "uf").strip()
    if not username:
        raise ConfigurationError("ssh.username must not be empty", stage="configuration")
    return SshConfig(port=port, username=username)


def _load_versions(
    parser: configparser.ConfigParser,
    enabled_items: Iterable[UpgradeItemType],
) -> VersionsConfig:
    known_keys = set(_VERSION_KEYS.values())
    _validate_keys(parser, "Versions", (), known_keys)
    section = parser["Versions"]
    enabled = tuple(enabled_items)
    required_keys = {_VERSION_KEYS[item] for item in enabled}
    missing = sorted(required_keys - set(section.keys()))
    if missing:
        raise ConfigurationError(
            f"[Versions] is missing targets for enabled modules: {', '.join(missing)}",
            stage="configuration",
        )
    item_for_key = {key: item for item, key in _VERSION_KEYS.items()}
    targets: dict[UpgradeItemType, Version] = {}
    for key, raw in section.items():
        try:
            targets[item_for_key[key]] = Version.parse(raw.strip())
        except VersionParseError as exc:
            raise ConfigurationError(
                f"[Versions] {key} is not a valid version: {raw!r}",
                stage="configuration",
                cause=exc,
            ) from exc
    return VersionsConfig(targets=make_targets(targets))


def _parse_items(raw: str) -> tuple[UpgradeItemType, ...]:
    values = [part.strip().lower() for part in raw.split(",")]
    if not values or any(not value for value in values):
        raise ConfigurationError(
            "common.items must be a comma-separated list of module names",
            stage="configuration",
        )
    items: list[UpgradeItemType] = []
    for value in values:
        try:
            items.append(UpgradeItemType(value))
        except ValueError as exc:
            allowed = ", ".join(item.value for item in UpgradeItemType)
            raise ConfigurationError(
                f"unknown module {value!r} in common.items; allowed: {allowed}",
                stage="configuration",
                cause=exc,
            ) from exc
    return canonical_order(items)


def _parse_bool(raw: str, name: str) -> bool:
    """严格解析布尔值；避免真值表猜测导致误开启 CO0 写路径。"""
    value = raw.strip().lower()
    if value in {"true", "1"}:
        return True
    if value in {"false", "0"}:
        return False
    raise ConfigurationError(
        f"{name} must be true/false (or 1/0): {raw!r}",
        stage="configuration",
    )


def _parse_int(raw: str, name: str, *, minimum: int, maximum: int) -> int:
    try:
        value = int(raw.strip(), 10)
    except ValueError as exc:
        raise ConfigurationError(
            f"{name} must be an integer: {raw!r}",
            stage="configuration",
            cause=exc,
        ) from exc
    if value < minimum or value > maximum:
        raise ConfigurationError(
            f"{name} must be between {minimum} and {maximum}, got {value}",
            stage="configuration",
        )
    return value


def _parse_float(raw: str, name: str, *, minimum: float, maximum: float) -> float:
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ConfigurationError(
            f"{name} must be a number: {raw!r}",
            stage="configuration",
            cause=exc,
        ) from exc
    if not math.isfinite(value) or value < minimum or value > maximum:
        raise ConfigurationError(
            f"{name} must be a finite number between {minimum} and {maximum}, got {raw!r}",
            stage="configuration",
        )
    return value


def _parse_flash_retry(raw: str) -> int:
    value = _parse_int(raw, "common.flash_retry", minimum=0, maximum=3)
    if value != 0:
        raise ConfigurationError(
            "common.flash_retry must be 0 in the initial release",
            stage="configuration",
        )
    return value


def _resolve_config_path(root: Path, raw: str, name: str) -> Path:
    try:
        return resolve_within(root, raw.strip())
    except ResourceValidationError as exc:
        raise ConfigurationError(
            f"{name} escapes the project root: {raw!r}",
            stage="configuration",
            cause=exc,
        ) from exc
