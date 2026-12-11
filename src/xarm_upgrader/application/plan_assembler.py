"""把设备快照装配成完整的 ``UpgradePlan``。

本模块不连接设备、不读版本、不获取锁；输入只有 ``DeviceSnapshot`` 和
``AppConfig``，输出是可在写操作前审计的计划。包解析由注入的
``PackageValidator`` 完成，测试可以替换成 fake。
"""

from __future__ import annotations

from xarm_upgrader.application.models import DeviceSnapshot
from xarm_upgrader.application.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter
from xarm_upgrader.application.report_projection import package_selection_line, plan_note_lines
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.enums.version import VersionDecision
from xarm_upgrader.domain.exceptions import DeviceReadError, VersionPolicyError
from xarm_upgrader.domain.models.device import DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.upgrade import UpgradeItem, UpgradePlan
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.policies.ordering import canonical_order
from xarm_upgrader.domain.policies.version_policy import assess_version
from xarm_upgrader.upgrades.package_validation import PackageValidator


class PlanAssembler:
    """按固定顺序逐模块判定并解析唯一包。"""

    def __init__(
        self,
        resolver: PackageValidator | None = None,
        *,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._resolver = resolver or PackageValidator()
        self._reporter = reporter

    def build(self, snapshot: DeviceSnapshot, config: AppConfig) -> UpgradePlan:
        """生成完整计划；目标版本只来自配置，不从包名反推。"""
        device = snapshot.device
        versions = snapshot.versions
        device_log = self._reporter.for_device(device.ip)
        device_log.info(
            "plan: resolving packages for %d enabled module(s)",
            len(config.common.enabled_items),
        )

        items: list[UpgradeItem] = []
        notes: list[str] = []
        warnings = list(snapshot.warnings)
        for item in canonical_order(config.common.enabled_items):
            target = config.target_for(item)
            items.append(
                _plan_item(
                    item,
                    target,
                    device=device,
                    versions=versions,
                    config=config,
                    resolver=self._resolver,
                    notes=notes,
                )
            )

        # 包选择发生在计划阶段；在这里记录一次，确保预览和生产批次都能看到
        # 实际会使用的路径、大小与 SHA256（SKIPPED 模块没有包，不记录）。
        for planned in items:
            if planned.package is not None:
                self._reporter.for_device(device.ip, planned.item.value).info(
                    "%s", package_selection_line(planned.package)
                )
        for line in plan_note_lines(tuple(notes)):
            device_log.info("%s", line)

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


def _plan_item(
    item: UpgradeItemType,
    target: Version,
    *,
    device: DeviceInfo,
    versions: DeviceVersions,
    config: AppConfig,
    resolver: PackageValidator,
    notes: list[str],
) -> UpgradeItem:
    """判定单个模块：SKIPPED 或 READY（附带唯一包）。

    ``notes`` 收集审计信息（如“包里哪个二进制被选中”），不是警告——正常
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
    resolver: PackageValidator,
    notes: list[str],
) -> UpgradeItem:
    """Servo 是多轴模块，必须逐轴判定，不能只看一个代表值。

    ``get_servo_version(8)`` 的返回里 ``'*.*.*'`` 不代表“该轴不存在”，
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
    未启用的模块取设备当前版本——这样“只升一块、另一块留在旧次版本”的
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


__all__ = ["PlanAssembler"]
