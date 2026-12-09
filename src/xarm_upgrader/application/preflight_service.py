"""Local resource checks and the device-preflight skeleton."""

from __future__ import annotations

import os
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.xarm_controller.architecture import ensure_supported_architecture
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.enums.version import VersionDecision
from xarm_upgrader.domain.exceptions import (
    ArchitectureMismatchError,
    ConfigurationError,
    DeviceIdentityError,
    DeviceReadError,
    ResourceValidationError,
    UpgradeError,
    VersionPolicyError,
)
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.policies.identity import (
    SUPPORTED_UPGRADE_ARM_MODEL,
    ensure_upgrade_supported,
)
from xarm_upgrader.domain.policies.ordering import canonical_order
from xarm_upgrader.domain.policies.version_policy import assess_version
from xarm_upgrader.domain.ports import DeviceSession, VerificationOutputControl
from xarm_upgrader.infrastructure.logging import DeviceLoggerAdapter, progress_logger
from xarm_upgrader.upgrades.drivers.package_rules import driver_package_directory
from xarm_upgrader.upgrades.firmware.package import read_declared_version
from xarm_upgrader.upgrades.package_rules import (
    iter_package_candidates,
    package_directory,
    parse_package_filename,
)
from xarm_upgrader.upgrades.resolver import PackageResolver
from xarm_upgrader.upgrades.studio.package import read_package_info

_DRIVER_ITEMS = frozenset(
    {
        UpgradeItemType.SERVO,
        UpgradeItemType.END_IO,
        UpgradeItemType.SAFE,
        UpgradeItemType.PWR,
    }
)
_ARM_TOOL_ARCHIVE = "arm_tool.tar.gz"

#: 预检 CO0 辅助等待 servo/end_io 版本可读的时限。
CO0_PREFLIGHT_TIMEOUT_S = 30.0
#: 预检 CO0 辅助的重试间隔。
CO0_PREFLIGHT_POLL_S = 0.5


@dataclass(frozen=True, slots=True)
class LocalResourceReport:
    """Paths checked successfully and non-fatal warnings."""

    checked: tuple[Path, ...]
    warnings: tuple[str, ...]


class PreflightService:
    """Validate local resources, then build a per-device plan."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        co0_timeout_s: float = CO0_PREFLIGHT_TIMEOUT_S,
        co0_poll_s: float = CO0_PREFLIGHT_POLL_S,
    ) -> None:
        self._clock = clock
        self._sleep = sleep
        self._co0_timeout_s = co0_timeout_s
        self._co0_poll_s = co0_poll_s

    def validate_local_resources(self, config: AppConfig) -> LocalResourceReport:
        """Check local config resources without opening any device connection.

        This catches missing packages or tools before a batch starts, as
        required by docs/CONFIGURATION.md §7.

        它对每个启用的**非驱动**模块额外做包内容校验（固件包结构与自述版本、
        Studio 双层结构与关键文件）。驱动板包与设备相关（需要机型、控制器 SN、
        当前版本才能选包），本地预检只确认"目录里存在精确版本的候选"，真正的
        内容校验发生在设备连接后的 ``PackageResolver``。
        """
        package_root = config.paths.package_root
        _ensure_directory(package_root, "package root")
        checked: list[Path] = [package_root]
        warnings: list[str] = []

        for item in config.common.enabled_items:
            target = config.versions.target_for(item)
            # 驱动板使用带代际/机型子目录的路径（如 driver/servo/xarm1305），
            # 与选包规则保持一致；否则会把别的代际目录里的 BIN 算进候选。
            directory = (
                driver_package_directory(package_root, item)
                if item in _DRIVER_ITEMS
                else package_directory(package_root, item)
            )
            _ensure_directory(directory, f"{item.value} package directory")
            candidates = iter_package_candidates(directory, item, target)
            if not candidates:
                raise ResourceValidationError(
                    f"no package for enabled module {item.value} version "
                    f"{target.normalized} under {directory}",
                    stage="resources",
                )
            checked.extend(candidates)
            counts: Counter[str | None] = Counter()
            for candidate in candidates:
                parsed = parse_package_filename(item, candidate.name)
                if parsed is not None:
                    architecture = (
                        None if parsed.architecture is None else parsed.architecture.value
                    )
                    counts[architecture] += 1
            for architecture, count in counts.items():
                if count > 1:
                    arch_label = architecture or "unqualified"
                    warnings.append(
                        f"{count} {item.value} candidates for architecture "
                        f"{arch_label}; package resolution will require manual disambiguation"
                    )

            # 固件与 Studio 的内容校验与设备无关（架构与版本都在文件名里），
            # 可以在连接设备之前完成；驱动板包需要设备信息，留到包解析阶段。
            if item is UpgradeItemType.FIRMWARE:
                _check_firmware_package(candidates, target)
            elif item is UpgradeItemType.STUDIO:
                _check_studio_package(candidates, target)

        enabled = set(config.common.enabled_items)
        if enabled & _DRIVER_ITEMS:
            tool_dir = config.paths.flash_tool_dir
            _ensure_directory(tool_dir, "flash tool directory")
            tool_archive = tool_dir / _ARM_TOOL_ARCHIVE
            _ensure_readable_file(tool_archive, "ARM flash tool archive")
            checked.extend((tool_dir, tool_archive))

        return LocalResourceReport(
            checked=tuple(checked),
            warnings=tuple(warnings),
        )

    def build_plan(self, session: DeviceSession, request: BatchRequest) -> UpgradePlan:
        """读取设备身份与版本，构建完整计划。

        默认只读。显式开启 ``common.preflight_co0`` 时，本方法会在读取
        身份前把 CO0 置高、身份读取后拉低再拉高，以便读取 servo/end_io
        版本；这是唯一允许的写操作，且只写可逆数字输出，不使能电机、
        不发送运动命令，结束后必定恢复 CO0 原值。

        顺序（任一失败立即抛异常，不继续）：

        1. 连接设备；
        2. 读架构 → 初版只接受 aarch64；
        3. 读身份，并要求身份快照里的架构与第 2 步一致（两处独立读取，
           不一致说明设备状态自相矛盾）；
        4. 校验可升级组合：只有 XS1305 + DG1000 放行；
        5. 读六类版本；
        6. 按固定顺序逐模块判定 → 解析唯一包；
        7. 汇总 ``requires_reboot``。

        计划里的目标版本全部来自配置（``request.config.target_for``），
        不从包名反推——包名只能用来**查找**包，不能定义"目标"。

        模块顺序在这里重新用 ``canonical_order`` 规范化一次，不信任上游：
        ``AppConfig`` 是公开模型，调用方可能绕过配置加载器直接构造它。

        设备锁不在这里获取：锁保护的是写操作阶段，锁只在计划构建成功、
        准备进入写操作之前才获取。
        """
        config = request.config
        device_log = progress_logger(str(getattr(session, "ip", "-")))
        device_log.info("connect: opening the device session")
        session.connect(timeout_s=config.common.connect_timeout_s)
        device_log.info("connect: session established")

        architecture = ensure_supported_architecture(session.read_architecture())
        device_log.info("architecture: %s", architecture.value)
        output = self._preflight_output(session, config)
        warnings: list[str] = []
        try:
            if output is not None:
                device_log.warning(
                    "preflight CO0 assist enabled: setting CO0 high before identity "
                    "read; no motion commands"
                )
                warnings.append(
                    "preflight CO0 assist enabled: CO0 is set high before identity "
                    "read, reopened after identity, and restored; no motion commands"
                )
                output.set_high()

            device = session.read_identity()
            device_log.info(
                "identity: arm_sn=%s model=%s controller_sn=%s controller=%s "
                "axes=%d device_type=%s",
                device.arm_sn,
                device.arm_model.value,
                device.controller_sn,
                device.controller_model.value,
                device.axis_count,
                device.device_type,
            )
            _ensure_identity_matches_session(
                device,
                architecture=architecture,
                ip=session.ip,
            )
            # 识别与可升级分离：XF1305/XI1305 仍可读出身份供诊断，但只有
            # XS1305 + DG1000 允许继续读取版本、解析包并进入写操作。
            # ``allow_arm_models`` 是显式的临时测试例外，必须写入 warnings。
            ensure_upgrade_supported(
                device,
                allowed_arm_models=config.common.allow_arm_models,
            )
            if (
                device.arm_model is not SUPPORTED_UPGRADE_ARM_MODEL
                and device.arm_model in config.common.allow_arm_models
            ):
                warnings.append(
                    f"arm model {device.arm_model.value} is allowed by explicit "
                    "allow_arm_models; official support remains XS1305 + DG1000"
                )
            if output is not None:
                # 读取身份会关闭 servo/end_io 版本窗口；必须低→高重新打开。
                output.reopen()
                versions = self._read_versions_with_co0_retry(session, device_log)
            else:
                versions = session.read_versions()
        finally:
            if output is not None:
                output.restore()

        device_log.info(
            "versions: firmware=%s studio=%s end_io=%s safe=%s pwr=%s servo_axes=%d",
            _version_text(versions.firmware),
            _version_text(versions.studio),
            _version_text(versions.end_io),
            _version_text(versions.safe),
            _version_text(versions.pwr),
            len(versions.servo),
        )

        resolver = PackageResolver()
        items: list[UpgradeItem] = []
        notes: list[str] = []
        device_log.info(
            "plan: resolving packages for %d enabled module(s)",
            len(config.common.enabled_items),
        )

        for item in canonical_order(config.common.enabled_items):
            target = config.target_for(item)
            planned = _plan_item(
                item,
                target,
                device=device,
                versions=versions,
                config=config,
                resolver=resolver,
                notes=notes,
            )
            items.append(planned)

        _append_safe_pwr_minor_warning(items, versions, warnings)
        requires_reboot = any(item.state is ModuleState.READY for item in items)
        return UpgradePlan(
            device=device,
            items=tuple(items),
            versions=versions,
            requires_reboot=requires_reboot,
            warnings=tuple(warnings),
            notes=tuple(notes),
        )

    def _preflight_output(
        self,
        session: DeviceSession,
        config: AppConfig,
    ) -> VerificationOutputControl | None:
        """按配置返回 CO0 控制对象；默认关闭时不触碰任何输出。"""
        if not config.common.preflight_co0:
            return None
        control = getattr(session, "verification_output", None)
        if control is None:
            raise ConfigurationError(
                "common.preflight_co0 is enabled but the device session does not "
                "provide CO0 output control",
                stage="preflight-co0",
            )
        return control

    def _read_versions_with_co0_retry(
        self,
        session: DeviceSession,
        device_log: DeviceLoggerAdapter,
    ) -> DeviceVersions:
        """在 CO0 高电平窗口内轮询版本，直到可读或超时。"""
        started = self._clock()
        last_error: UpgradeError | None = None
        while True:
            try:
                return session.read_versions()
            except UpgradeError as exc:
                last_error = exc
                device_log.info("preflight CO0: versions not ready yet: %s", exc)
            if self._clock() - started >= self._co0_timeout_s:
                assert last_error is not None
                raise last_error
            self._sleep(self._co0_poll_s)


def _ensure_identity_matches_session(
    device: DeviceInfo,
    *,
    architecture: Architecture,
    ip: str,
) -> None:
    """身份快照必须与本次会话的独立读取结果一致。

    架构有两个来源：SSH ``uname -m``（主依据）与 SDK 连接后的设备快照。
    两者不一致说明设备状态自相矛盾（连错设备、或读到缓存），不能任选其一
    继续——选错会导致传错架构的包。

    IP 同理：会话连的是 ``ip``，身份里的 IP 必须就是它。不一致意味着
    读到了别的设备的数据。
    """
    if device.architecture is not architecture:
        raise ArchitectureMismatchError(
            f"uname -m reports {architecture.value} but the device identity "
            f"reports {device.architecture.value}; refusing to build a plan",
            stage="identity",
        )
    if not device.ip or not device.ip.strip():
        raise DeviceIdentityError("device identity has an empty IP", stage="identity")
    if device.ip != ip:
        raise DeviceIdentityError(
            f"device identity IP {device.ip!r} does not match the session IP {ip!r}",
            stage="identity",
        )


def _plan_item(
    item: UpgradeItemType,
    target: Version,
    *,
    device: DeviceInfo,
    versions: DeviceVersions,
    config: AppConfig,
    resolver: PackageResolver,
    notes: list[str],
) -> UpgradeItem:
    """判定单个模块：SKIPPED 或 READY（附带唯一包）。

    ``notes`` 收集审计信息（如"包里哪个二进制被选中"），不是警告——正常
    结果不该混进 warnings。
    """
    if item is UpgradeItemType.SERVO:
        return _plan_servo(
            target,
            device=device,
            versions=versions,
            config=config,
            resolver=resolver,
            notes=notes,
        )

    current = versions.single_item_version(item)
    if current is None:
        raise DeviceReadError(
            f"{item.value} version could not be read from the device",
            stage=item.value,
        )
    assessment = assess_version(current, target)
    if assessment.decision is VersionDecision.BLOCK:
        raise VersionPolicyError(
            f"{item.value}: {assessment.reason}",
            stage=item.value,
        )
    if assessment.decision is VersionDecision.SKIP:
        return UpgradeItem(
            item=item,
            target_version=target,
            current_version=current,
            state=ModuleState.SKIPPED,
        )

    resolved = resolver.resolve(
        item,
        target,
        device=device,
        versions=versions,
        package_root=config.paths.package_root,
    )
    notes.extend(f"{item.value}: {note}" for note in resolved.notes)
    return UpgradeItem(
        item=item,
        target_version=target,
        current_version=current,
        package=resolved.package,
        state=ModuleState.READY,
    )


def _plan_servo(
    target: Version,
    *,
    device: DeviceInfo,
    versions: DeviceVersions,
    config: AppConfig,
    resolver: PackageResolver,
    notes: list[str],
) -> UpgradeItem:
    """Servo 是多轴模块，必须逐轴判定，不能只看一个代表值。

    ``get_servo_version(8)`` 的返回里 ``'*.*.*'`` 不代表"该轴不存在"，
    所以轴数由 ``device.axis_count`` 决定，缺失的轴直接阻断（适配器已保证
    每一轴都读取成功才会构造出 ``AxisVersion``）。
    """
    axis_versions = versions.servo
    if len(axis_versions) != device.axis_count:
        raise DeviceReadError(
            f"servo versions cover {len(axis_versions)} axes but the device reports "
            f"{device.axis_count}; refusing to plan a partial servo upgrade",
            stage=UpgradeItemType.SERVO.value,
        )
    if not axis_versions:
        raise DeviceReadError(
            "servo versions are unavailable; refusing to plan a servo upgrade",
            stage=UpgradeItemType.SERVO.value,
        )

    decisions = [(axis, assess_version(axis.version, target)) for axis in axis_versions]
    for axis, assessment in decisions:
        if assessment.decision is VersionDecision.BLOCK:
            raise VersionPolicyError(
                f"servo axis {axis.axis}: {assessment.reason}",
                stage=UpgradeItemType.SERVO.value,
            )

    all_skip = all(assessment.decision is VersionDecision.SKIP for _, assessment in decisions)
    representative = (
        axis_versions[0].version
        if len({axis.version.triple for axis in axis_versions}) == 1
        else None
    )
    if all_skip:
        return UpgradeItem(
            item=UpgradeItemType.SERVO,
            target_version=target,
            current_version=representative,
            state=ModuleState.SKIPPED,
            axis_versions=axis_versions,
        )

    resolved = resolver.resolve(
        UpgradeItemType.SERVO,
        target,
        device=device,
        versions=versions,
        package_root=config.paths.package_root,
    )
    notes.extend(f"servo: {note}" for note in resolved.notes)
    return UpgradeItem(
        item=UpgradeItemType.SERVO,
        target_version=target,
        current_version=representative,
        package=resolved.package,
        state=ModuleState.READY,
        axis_versions=axis_versions,
    )


def _append_safe_pwr_minor_warning(
    items: list[UpgradeItem],
    versions: DeviceVersions,
    warnings: list[str],
) -> None:
    """Safe 与 PWR 应保持同一 ``major.minor``，不一致时只写警告。

    平台在 2026-12-07 指出两块电源管理板属于同一固件族，次版本差距过大
    可能不兼容；H20 中 Safe 5.6.14 / PWR 5.5.4 的组合随后让控制器进入
    not ready。当前证据还不足以硬阻断（根因待平台确认），因此只在本次运行
    涉及 Safe/PWR 至少一项时，比较**升级后的生效版本**并写 ``warnings``。

    生效版本：模块为 ``READY`` 时取配置目标，``SKIPPED`` 时取当前版本，
    未启用的模块取设备当前版本——这样"只升一块、另一块留在旧次版本"的
    组合也会被提示，而不是只看配置目标。
    """
    planned = {item.item: item for item in items}
    if UpgradeItemType.SAFE not in planned and UpgradeItemType.PWR not in planned:
        return

    effective: dict[UpgradeItemType, Version | None] = {}
    for item in (UpgradeItemType.SAFE, UpgradeItemType.PWR):
        planned_item = planned.get(item)
        if planned_item is None:
            effective[item] = versions.single_item_version(item)
        elif planned_item.state is ModuleState.READY:
            effective[item] = planned_item.target_version
        else:
            effective[item] = planned_item.current_version

    safe = effective[UpgradeItemType.SAFE]
    pwr = effective[UpgradeItemType.PWR]
    if safe is None or pwr is None or safe.major is None or pwr.major is None:
        return
    if (safe.major, safe.minor) == (pwr.major, pwr.minor):
        return
    warnings.append(
        f"safe {safe.normalized} and pwr {pwr.normalized} differ in major.minor; "
        "Safe and PWR driver firmware should share the same minor version and a "
        "large gap may be incompatible (platform confirmation pending)"
    )


def _version_text(version: Version | None) -> str:
    return "-" if version is None else version.normalized


def _ensure_directory(path: Path, label: str) -> None:
    if not path.is_dir():
        raise ResourceValidationError(
            f"{label} is missing or not a directory: {path}",
            stage="resources",
        )


def _ensure_readable_file(path: Path, label: str) -> None:
    if path.is_symlink() or not path.is_file():
        raise ResourceValidationError(
            f"{label} is missing or not a regular file: {path}",
            stage="resources",
        )
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ResourceValidationError(
            f"cannot inspect {label} {path}: {exc}",
            stage="resources",
            cause=exc,
        ) from exc
    if size <= 0:
        raise ResourceValidationError(
            f"{label} is empty: {path}",
            stage="resources",
        )
    if not os.access(path, os.R_OK):
        raise ResourceValidationError(
            f"{label} is not readable: {path}",
            stage="resources",
        )


def _check_firmware_package(candidates: tuple[Path, ...], target: Version) -> None:
    """本地校验固件包结构与自述版本。

    预检阶段还不知道 ``device_type``，因此这里只检查"包内 ``version.txt``
    可读且与目标一致"；具体机型二进制在设备连接后由 ``PackageResolver``
    校验。结构损坏或不一致直接报错——传一个坏包上去毫无意义。

    校验通过不产生警告：正常结果不该出现在 warnings 里。
    """
    for candidate in candidates:
        declared = read_declared_version(candidate)
        if not declared.same_as(target):
            raise ResourceValidationError(
                f"firmware package {candidate} declares version {declared.normalized} "
                f"but the configured target is {target.normalized}",
                stage="resources",
            )


def _check_studio_package(candidates: tuple[Path, ...], target: Version) -> None:
    """本地校验 Studio 双层包结构与关键文件；自述版本必须与目标一致。"""
    for candidate in candidates:
        info = read_package_info(candidate)
        declared = Version.try_parse(info.version)
        if not declared.is_parseable:
            raise ResourceValidationError(
                f"studio package {candidate} declares an unparseable version {info.version!r}",
                stage="resources",
            )
        if not declared.same_as(target):
            raise ResourceValidationError(
                f"studio package {candidate} declares version {declared.normalized} "
                f"but the configured target is {target.normalized}",
                stage="resources",
            )
