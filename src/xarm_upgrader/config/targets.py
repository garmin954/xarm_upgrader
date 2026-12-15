"""目标 IP 解析与持有状态：优先级、默认文件与 CLI 策略的唯一实现。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from xarm_upgrader.config.ips import normalize_ip, normalize_ips, parse_ip_file
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.exceptions import ConfigurationError
from xarm_upgrader.utils.paths import resolve_input_path

_CLI_EXPLICIT_TARGET_MESSAGES = {
    "reboot": (
        "--reboot requires --ip or --ip-file; refusing to reboot the default IP file implicitly"
    ),
    "unlock": (
        "--unlock requires --ip or --ip-file; refusing to inspect or remove "
        "locks on the default IP file implicitly"
    ),
}


@dataclass(frozen=True, slots=True)
class TargetCheck:
    """``--check`` 的目标摘要与告警。"""

    status: str
    warnings: tuple[str, ...] = ()


class TargetSet:
    """持有目标 IP 与可选 IP 文件，并在每次操作时统一解析目标。

    构造时遵循显式 ``ips`` > ``ip_file`` > 空；操作时显式参数为空则回退到
    对象持有的目标。该对象不默认读取配置中的 ``common.ip_file``。
    """

    def __init__(
        self,
        config: AppConfig,
        *,
        ips: Sequence[str] | str | None = None,
        ip_file: str | Path | None = None,
    ) -> None:
        self._ip_file = _resolve_ip_file(config.root, ip_file)
        self._ips = _initial_ips(ips, self._ip_file)

    @property
    def ips(self) -> tuple[str, ...]:
        """当前持有的规范化目标 IP。"""
        return self._ips

    @property
    def ip_file(self) -> Path | None:
        """构造时记录的 IP 文件路径；未提供时为 ``None``。"""
        return self._ip_file

    def add(self, ip: str) -> None:
        """追加一个 IPv4 地址到内存目标列表；重复地址不重复添加。"""
        if not isinstance(ip, str):
            raise ConfigurationError(
                f"IP must be a string, got {type(ip).__name__}",
                stage="targets",
            )
        normalized = normalize_ip(ip)
        if normalized not in self._ips:
            self._ips = (*self._ips, normalized)

    def select(self, ips: Sequence[str] | str | None = None) -> tuple[str, ...]:
        """选出本次操作目标；显式参数为空时回退到对象持有的目标。"""
        if ips is None:
            selected = self._ips
        elif isinstance(ips, str):
            selected = self._ips if not ips.strip() else normalize_ips([ips])
        else:
            values = tuple(ips)
            selected = self._ips if not values else normalize_ips(values)
        return self._require_non_empty(selected)

    def _require_non_empty(self, selected: tuple[str, ...]) -> tuple[str, ...]:
        if selected:
            return selected
        if self._ip_file is not None and not self._ips:
            raise ConfigurationError(
                f"no target IP addresses were found in {self._ip_file}",
                stage="targets",
            )
        raise ConfigurationError(
            "no target IPs configured; pass ips or call add_ip() first",
            stage="targets",
        )


class TargetPolicy:
    """CLI 与 Python 入口共用的目标策略。"""

    def __init__(self, config: AppConfig) -> None:
        self._config = config

    def held(
        self,
        *,
        ips: Sequence[str] | str | None = None,
        ip_file: str | Path | None = None,
    ) -> TargetSet:
        """创建持有目标状态，遵循显式 ``ips`` > ``ip_file`` > 空。"""
        return TargetSet(self._config, ips=ips, ip_file=ip_file)

    def cli_upgrade_sources(
        self,
        ip: str | None,
        ip_file: str | Path | None,
    ) -> tuple[tuple[str, ...] | None, str | Path | None]:
        """CLI 升级目标来源：``--ip`` > ``--ip-file`` > 配置默认 IP 文件。"""
        if ip:
            return (ip,), ip_file
        if ip_file is not None:
            return None, ip_file
        if ip is None:
            return None, self._config.common.ip_file
        return None, None

    def require_explicit_cli_targets(
        self,
        ip: str | None,
        ip_file: str | Path | None,
        *,
        command: str,
    ) -> None:
        """CLI 的 reboot/unlock 必须显式给出目标，不得隐式使用默认文件。"""
        if ip is not None or ip_file is not None:
            return
        message = _CLI_EXPLICIT_TARGET_MESSAGES.get(
            command,
            f"{command} requires --ip or --ip-file",
        )
        raise ConfigurationError(message, stage="targets")

    def check(self, ip: str | None, ip_file: str | Path | None) -> TargetCheck:
        """生成 ``--check`` 的目标摘要与告警，不连接设备。"""
        warnings: list[str] = []
        if ip is not None:
            normalized = normalize_ip(ip)
            if ip_file is not None:
                warnings.append("--ip was provided; --ip-file is ignored")
            status = f"{normalized} (from --ip)"
        elif ip_file is not None:
            path = resolve_input_path(self._config.root, ip_file)
            ips = parse_ip_file(path)
            if not ips:
                warnings.append(f"IP file contains no active addresses: {path}")
            status = f"{len(ips)} address(es) from {path}"
        else:
            path = self._config.common.ip_file
            if not path.exists():
                warnings.append(f"default IP file does not exist: {path}")
                status = f"not checked (missing {path})"
            else:
                ips = parse_ip_file(path)
                if not ips:
                    warnings.append(f"default IP file contains no active addresses: {path}")
                status = f"{len(ips)} address(es) from {path}"
        return TargetCheck(status=status, warnings=tuple(warnings))


def _resolve_ip_file(root: Path, ip_file: str | Path | None) -> Path | None:
    if ip_file is None:
        return None
    if not isinstance(ip_file, (str, Path)):
        raise ConfigurationError(
            f"ip_file must be a path, got {type(ip_file).__name__}",
            stage="targets",
        )
    return resolve_input_path(root, ip_file)


def _initial_ips(
    ips: Sequence[str] | str | None,
    ip_file: Path | None,
) -> tuple[str, ...]:
    if ips is not None:
        if isinstance(ips, str):
            normalized = () if not ips.strip() else normalize_ips([ips])
        else:
            normalized = normalize_ips(ips)
        if normalized:
            return normalized
    if ip_file is not None:
        return parse_ip_file(ip_file)
    return ()


__all__ = ["TargetCheck", "TargetPolicy", "TargetSet"]
