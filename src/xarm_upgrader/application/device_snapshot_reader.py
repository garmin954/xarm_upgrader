"""设备预检读取：连接、架构、身份、CO0 版本窗口与版本快照。

本模块只负责“读取并校验设备状态”，不决定模块升级顺序、不解析包、不生成
``UpgradePlan``。这样计划装配可以在没有会话的情况下单独测试。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import nullcontext

from xarm_upgrader.application.co0_version_window import (
    CO0_VERSION_POLL_S,
    CO0_VERSION_TIMEOUT_S,
    Co0VersionWindow,
)
from xarm_upgrader.application.models import DeviceSnapshot
from xarm_upgrader.application.progress import DEFAULT_PROGRESS_REPORTER, ProgressReporter
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.exceptions import (
    ArchitectureMismatchError,
    ConfigurationError,
    DeviceIdentityError,
)
from xarm_upgrader.domain.models.device import DeviceInfo
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.policies.architecture import ensure_supported_architecture
from xarm_upgrader.domain.policies.identity import (
    SUPPORTED_UPGRADE_ARM_MODELS,
    ensure_upgrade_supported,
)
from xarm_upgrader.domain.ports import PreflightSession, VerificationOutputControl


class DeviceSnapshotReader:
    """读取一台设备并返回不可变的预检快照。"""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        co0_timeout_s: float = CO0_VERSION_TIMEOUT_S,
        co0_poll_s: float = CO0_VERSION_POLL_S,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
    ) -> None:
        self._clock = clock
        self._sleep = sleep
        self._co0_timeout_s = co0_timeout_s
        self._co0_poll_s = co0_poll_s
        self._reporter = reporter

    def read(self, session: PreflightSession, config: AppConfig) -> DeviceSnapshot:
        """连接设备，按固定顺序读取身份与六类版本。

        顺序（任一失败立即抛异常，不继续）：

        1. 连接设备；
        2. 读架构 → 初版只接受 aarch64；
        3. 读身份，并要求身份快照里的架构与第 2 步一致（两处独立读取，
           不一致说明设备状态自相矛盾）；
        4. 校验可升级组合：XF1305 / XI1305 / XS1305 + DG1000 放行；
        5. 读六类版本；
        6. 返回身份/版本/读取阶段 warnings。

        设备锁不在这里获取：锁保护的是写操作阶段，锁只在计划构建成功、
        准备进入写操作之前才获取。
        """
        device_log = self._reporter.for_device(session.ip)
        device_log.info("connect: opening the device session")
        session.connect(timeout_s=config.common.connect_timeout_s)
        device_log.info("connect: session established")

        architecture = ensure_supported_architecture(session.read_architecture())
        device_log.info("architecture: %s", architecture.value)

        output = self._preflight_output(session, config)
        warnings: list[str] = []
        if output is not None:
            device_log.warning(
                "preflight CO0 assist enabled: setting CO0 high before identity "
                "read; no motion commands"
            )
            warnings.append(
                "preflight CO0 assist enabled: CO0 is set high before identity "
                "read, reopened after identity, and restored; no motion commands"
            )

        window_context = (
            Co0VersionWindow(
                session.read_versions,
                output,
                clock=self._clock,
                sleep=self._sleep,
                timeout_s=self._co0_timeout_s,
                poll_s=self._co0_poll_s,
                on_retry=lambda exc: device_log.info(
                    "preflight CO0: versions not ready yet: %s", exc
                ),
            )
            if output is not None
            else nullcontext(None)
        )
        with window_context as window:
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
            # 识别与可升级使用同一组 1305 机型；``allow_arm_models`` 只对
            # 未来机型生效，当前 XF/XI/XS 三种正式支持机型不需要它。
            ensure_upgrade_supported(
                device,
                allowed_arm_models=config.common.allow_arm_models,
            )
            if (
                device.arm_model not in SUPPORTED_UPGRADE_ARM_MODELS
                and device.arm_model in config.common.allow_arm_models
            ):
                warnings.append(
                    f"arm model {device.arm_model.value} is allowed by explicit "
                    "allow_arm_models; official models are XF1305/XI1305/XS1305"
                )
            if window is not None:
                # 读取身份会关闭 servo/end_io 版本窗口；必须低→高重新打开。
                window.reopen()
                versions = window.read()
            else:
                versions = session.read_versions()

        device_log.info(
            "versions: firmware=%s studio=%s end_io=%s safe=%s pwr=%s servo_axes=%d",
            _version_text(versions.firmware),
            _version_text(versions.studio),
            _version_text(versions.end_io),
            _version_text(versions.safe),
            _version_text(versions.pwr),
            len(versions.servo),
        )
        return DeviceSnapshot(
            device=device,
            versions=versions,
            warnings=tuple(warnings),
        )

    def _preflight_output(
        self,
        session: PreflightSession,
        config: AppConfig,
    ) -> VerificationOutputControl | None:
        """按配置返回 CO0 控制对象；默认关闭时不触碰任何输出。"""
        if not config.common.preflight_co0:
            return None
        control = session.verification_output
        if control is None:
            raise ConfigurationError(
                "common.preflight_co0 is enabled but the device session does not "
                "provide CO0 output control",
                stage="preflight-co0",
            )
        return control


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


def _version_text(version: Version | None) -> str:
    return "-" if version is None else version.normalized


__all__ = ["DeviceSnapshotReader"]
