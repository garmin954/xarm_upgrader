"""读取控制器当前六类版本；按显式确认临时置高 CO0 并短时使能后自动恢复。"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import TypeVar, cast

from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.exceptions import (
    DeviceControlError,
    DeviceIdentityError,
    DeviceReadError,
    UpgradeAbort,
    UpgradeCancelled,
    UpgradeError,
    VerificationError,
)
from xarm_upgrader.domain.models.device import (
    DeviceVersions,
    VersionReadResult,
)
from xarm_upgrader.domain.policies.architecture import ensure_supported_architecture
from xarm_upgrader.domain.policies.identity import ensure_upgrade_supported
from xarm_upgrader.domain.ports import VersionSnapshotSession
from xarm_upgrader.progress import DEFAULT_PROGRESS_REPORTER, ProgressLogger, ProgressReporter

#: 等待电机使能状态上报的默认时限。
MOTOR_STATE_TIMEOUT_S = 10.0
#: 等待 mode/state 回读的默认时限。
STATE_TIMEOUT_S = 10.0
#: 使能后等待版本可读的默认时限。
VERSION_TIMEOUT_S = 30.0
#: 轮询间隔。
POLL_S = 0.5

_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class DeviceCurrentVersions:
    """一台控制器的当前版本读取结果。"""

    ip: str
    versions: DeviceVersions | None = None
    error_code: ErrorCode | None = None
    message: str | None = None
    warnings: tuple[str, ...] = ()
    temporary_enable_used: bool = False

    @property
    def succeeded(self) -> bool:
        return self.error_code is None and self.versions is not None


@dataclass(frozen=True, slots=True)
class CurrentVersionsResult:
    """一次当前版本读取的汇总结果。"""

    devices: tuple[DeviceCurrentVersions, ...]
    warnings: tuple[str, ...] = ()
    cancelled: bool = False

    @property
    def succeeded(self) -> bool:
        return not self.cancelled and all(device.succeeded for device in self.devices)


class CurrentVersionsCommand:
    """逐台读取当前六类版本；只有显式允许时才临时执行 CO0/使能并恢复。"""

    def __init__(
        self,
        factory: DeviceFactory,
        *,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        motor_state_timeout_s: float = MOTOR_STATE_TIMEOUT_S,
        state_timeout_s: float = STATE_TIMEOUT_S,
        version_timeout_s: float = VERSION_TIMEOUT_S,
        poll_s: float = POLL_S,
    ) -> None:
        self._factory = factory
        self._reporter = reporter
        self._clock = clock
        self._sleep = sleep
        self._motor_state_timeout_s = motor_state_timeout_s
        self._state_timeout_s = state_timeout_s
        self._version_timeout_s = version_timeout_s
        self._poll_s = poll_s

    def run(
        self,
        ips: Sequence[str],
        config: AppConfig,
        *,
        allow_temporary_enable: bool = False,
        cancellation: CancellationCheck | None = None,
    ) -> CurrentVersionsResult:
        """按输入顺序逐台读取；单台失败不阻止后续设备。"""
        token = cancellation or CancellationToken()
        devices: list[DeviceCurrentVersions] = []
        warnings: list[str] = []
        cancelled = False

        for ip in ips:
            if token.is_cancelled:
                cancelled = True
                break
            log = self._reporter.for_device(ip, "versions")
            session: VersionSnapshotSession | None = None
            try:
                session = cast(VersionSnapshotSession, self._factory.open(ip, config=config))
                result = self._read_device(
                    session,
                    ip,
                    config,
                    allow_temporary_enable=allow_temporary_enable,
                    cancellation=token,
                    log=log,
                )
            except UpgradeCancelled as exc:
                cancelled = True
                result = DeviceCurrentVersions(
                    ip=ip,
                    error_code=exc.code,
                    message=str(exc),
                )
                log.warning("version read cancelled: %s", exc)
            except UpgradeAbort as exc:
                result = DeviceCurrentVersions(
                    ip=ip,
                    error_code=exc.code,
                    message=str(exc),
                )
                log.warning("version read aborted: [%s] %s", exc.code.value, exc)
            finally:
                if session is not None:
                    try:
                        session.close()
                    except UpgradeAbort as exc:
                        warnings.append(
                            f"{ip}: closing the session or releasing the device lock failed: {exc}"
                        )
                        log.warning(
                            "closing the session or releasing the device lock failed: %s",
                            exc,
                        )
            devices.append(result)
            if cancelled:
                break

        if token.is_cancelled:
            cancelled = True
        return CurrentVersionsResult(
            devices=tuple(devices),
            warnings=tuple(warnings),
            cancelled=cancelled,
        )

    def _read_device(
        self,
        session: VersionSnapshotSession,
        ip: str,
        config: AppConfig,
        *,
        allow_temporary_enable: bool,
        cancellation: CancellationCheck,
        log: ProgressLogger,
    ) -> DeviceCurrentVersions:
        """连接、校验身份与架构后读取版本；必要时进入临时使能分支。"""
        cancellation.raise_if_cancelled("versions")
        session.connect(timeout_s=config.common.connect_timeout_s)
        cancellation.raise_if_cancelled("versions")
        architecture = ensure_supported_architecture(session.read_architecture())
        identity = session.read_identity()
        if identity.architecture is not architecture:
            raise DeviceIdentityError(
                f"device identity reports {identity.architecture.value} but uname -m "
                f"reported {architecture.value}; refusing to continue",
                stage="identity",
            )
        ensure_upgrade_supported(
            identity,
            allowed_arm_models=config.common.allow_arm_models,
        )

        log.info("reading current versions (all six modules)")
        try:
            read_result = session.read_all_versions()
        except DeviceReadError as exc:
            if not allow_temporary_enable:
                log.warning("version read failed: %s", exc)
                return DeviceCurrentVersions(
                    ip=ip,
                    error_code=exc.code,
                    message=(
                        f"{exc}; temporary CO0/arm enable was not allowed; confirm the "
                        "arm is in a safe pose and pass allow_temporary_enable=True to "
                        "retry with automatic restore"
                    ),
                )
            return self._assist_and_read(
                session,
                ip,
                axis_count=identity.axis_count,
                initial_error=exc,
                cancellation=cancellation,
                log=log,
            )

        return DeviceCurrentVersions(
            ip=ip,
            versions=read_result.versions,
            warnings=read_result.warnings,
        )

    def _assist_and_read(
        self,
        session: VersionSnapshotSession,
        ip: str,
        *,
        axis_count: int,
        initial_error: DeviceReadError,
        cancellation: CancellationCheck,
        log: ProgressLogger,
    ) -> DeviceCurrentVersions:
        """临时置高 CO0 并使能机械臂读取版本，结束后始终尝试恢复。"""
        cancellation.raise_if_cancelled("version-assist")
        status = session.read_controller_status()
        if status.error_code != 0:
            raise DeviceControlError(
                "controller reported error_code="
                f"{status.error_code}; temporary enable requires an error-free controller. "
                "Release the emergency stop and clear controller errors before retrying",
                stage="version-assist",
            )
        states = self._poll_until(
            lambda: self._read_motor_states(session, axis_count),
            lambda value: True,
            timeout_s=self._motor_state_timeout_s,
            cancellation=cancellation,
            what="motor enable states",
        )
        if all(states[:axis_count]):
            log.info("arm is already enabled; retrying version read without CO0/enable writes")
            cancellation.raise_if_cancelled("versions")
            try:
                retry = session.read_all_versions()
            except DeviceReadError as exc:
                raise initial_error from exc
            return DeviceCurrentVersions(
                ip=ip,
                versions=retry.versions,
                warnings=retry.warnings,
            )
        if any(states[:axis_count]):
            raise DeviceControlError(
                "motor enable states are mixed; refusing temporary enable",
                stage="version-assist",
            )

        output = session.verification_output
        if output is None:
            raise DeviceControlError(
                "device session does not provide CO0 output control; refusing temporary enable",
                stage="version-assist",
            )

        log.warning(
            "read failed; temporarily setting CO0 high and enabling the arm to read "
            "versions; state will be restored automatically"
        )
        session.acquire_upgrade_lock()
        co0_attempted = False
        motor_attempted = False
        primary_error: BaseException | None = None
        versions_result: VersionReadResult | None = None
        try:
            cancellation.raise_if_cancelled("version-assist")
            co0_attempted = True
            output.set_high()
            motor_attempted = True
            session.set_motor_enable(True)
            self._poll_until(
                lambda: self._read_motor_states(session, axis_count),
                lambda value: all(value[:axis_count]),
                timeout_s=self._state_timeout_s,
                cancellation=cancellation,
                what="motor enable states",
            )
            session.set_arm_mode(0)
            self._poll_until(
                session.read_controller_status,
                lambda value: value.mode == 0,
                timeout_s=self._state_timeout_s,
                cancellation=cancellation,
                what="controller mode 0",
            )
            session.set_arm_state(0)
            self._poll_until(
                session.read_controller_status,
                lambda value: value.state == 0,
                timeout_s=self._state_timeout_s,
                cancellation=cancellation,
                what="controller state 0",
            )
            versions_result = self._read_versions_after_assist(session, cancellation)
        except BaseException as exc:
            primary_error = exc
            raise
        finally:
            restore_errors: list[str] = []
            if motor_attempted:
                try:
                    session.set_motor_enable(False)
                    self._poll_until(
                        lambda: self._read_motor_states(session, axis_count),
                        lambda value: all(not state for state in value[:axis_count]),
                        timeout_s=self._motor_state_timeout_s,
                        cancellation=None,
                        what="arm disabled state",
                    )
                except Exception as exc:
                    restore_errors.append(f"disabling the arm failed: {exc}")
            if co0_attempted:
                try:
                    output.restore()
                except Exception as exc:
                    restore_errors.append(f"restoring CO0 failed: {exc}")
            if restore_errors:
                raise VerificationError(
                    "temporary enable restore failed: " + "; ".join(restore_errors),
                    stage="version-assist",
                ) from primary_error

        if versions_result is None:
            raise DeviceControlError(
                "temporary enable did not produce a version snapshot",
                stage="version-assist",
            )
        log.info("temporary CO0/arm enable finished and device state restored")
        return DeviceCurrentVersions(
            ip=ip,
            versions=versions_result.versions,
            warnings=versions_result.warnings,
            temporary_enable_used=True,
        )

    def _read_versions_after_assist(
        self,
        session: VersionSnapshotSession,
        cancellation: CancellationCheck,
    ) -> VersionReadResult:
        """使能后轮询 SDK 版本，最后单独读取 Studio 版本并保留警告。"""
        started = self._clock()
        while True:
            cancellation.raise_if_cancelled("version-assist")
            try:
                result = session.read_all_versions(include_studio=False)
                break
            except DeviceReadError:
                if self._clock() - started >= self._version_timeout_s:
                    raise
                self._sleep(self._poll_s)

        warnings = list(result.warnings)
        studio = None
        try:
            studio = session.read_studio_version()
        except DeviceReadError as exc:
            warnings.append(str(exc))
        versions = result.versions
        if studio is not None:
            versions = replace(versions, studio=studio)
        return VersionReadResult(versions=versions, warnings=tuple(warnings))

    @staticmethod
    def _read_motor_states(
        session: VersionSnapshotSession,
        axis_count: int,
    ) -> tuple[bool, ...]:
        """读取全部轴电机状态并核对轴数。"""
        states = session.read_motor_enable_states()
        if len(states) < axis_count:
            raise DeviceReadError(
                f"motor enable states cover {len(states)} axes, expected {axis_count}",
                stage="version-assist",
            )
        return states

    def _poll_until(
        self,
        reader: Callable[[], _T],
        predicate: Callable[[_T], bool],
        *,
        timeout_s: float,
        cancellation: CancellationCheck | None,
        what: str,
    ) -> _T:
        """轮询读取直到满足条件或超时；恢复阶段不响应取消。"""
        started = self._clock()
        last_value: _T | None = None
        last_error: UpgradeError | None = None
        while True:
            if cancellation is not None:
                cancellation.raise_if_cancelled("version-assist")
            try:
                value = reader()
                last_value = value
                if predicate(value):
                    return value
            except UpgradeError as exc:
                last_error = exc
            if self._clock() - started >= timeout_s:
                if last_error is not None:
                    detail = f": {last_error}"
                elif last_value is not None:
                    detail = f": last value {last_value!r}"
                else:
                    detail = ""
                raise DeviceControlError(
                    f"{what} did not reach the expected state within {timeout_s:.1f}s{detail}",
                    stage="version-assist",
                    cause=last_error,
                )
            self._sleep(self._poll_s)


__all__ = [
    "CurrentVersionsCommand",
    "CurrentVersionsResult",
    "DeviceCurrentVersions",
]
