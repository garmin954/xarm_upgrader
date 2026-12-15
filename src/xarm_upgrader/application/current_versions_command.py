"""读取控制器当前六类版本；按显式确认临时置高 CO0 后自动恢复。"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import cast

from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.exceptions import (
    DeviceControlError,
    DeviceIdentityError,
    DeviceReadError,
    UpgradeAbort,
    UpgradeCancelled,
    VerificationError,
)
from xarm_upgrader.domain.models.device import (
    VersionReadResult,
)
from xarm_upgrader.domain.policies.architecture import ensure_supported_architecture
from xarm_upgrader.domain.policies.identity import ensure_upgrade_supported
from xarm_upgrader.domain.ports import VersionSnapshotSession
from xarm_upgrader.progress import DEFAULT_PROGRESS_REPORTER, ProgressLogger, ProgressReporter
from xarm_upgrader.results import CurrentVersionsResult, DeviceCurrentVersions

#: CO0 置高后等待版本可读的默认时限。
VERSION_TIMEOUT_S = 30.0
#: 轮询间隔。
POLL_S = 0.5


class CurrentVersionsCommand:
    """逐台读取当前六类版本；只有显式允许时才临时置高 CO0 并恢复。"""

    def __init__(
        self,
        factory: DeviceFactory,
        *,
        reporter: ProgressReporter = DEFAULT_PROGRESS_REPORTER,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        version_timeout_s: float = VERSION_TIMEOUT_S,
        poll_s: float = POLL_S,
    ) -> None:
        self._factory = factory
        self._reporter = reporter
        self._clock = clock
        self._sleep = sleep
        self._version_timeout_s = version_timeout_s
        self._poll_s = poll_s

    def run(
        self,
        ips: Sequence[str],
        config: AppConfig,
        *,
        allow_temporary_co0_high: bool = False,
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
                    allow_temporary_co0_high=allow_temporary_co0_high,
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
        allow_temporary_co0_high: bool,
        cancellation: CancellationCheck,
        log: ProgressLogger,
    ) -> DeviceCurrentVersions:
        """连接、校验身份与架构后读取版本；必要时置高 CO0 重读。"""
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
            if not allow_temporary_co0_high:
                log.warning("version read failed: %s", exc)
                return DeviceCurrentVersions(
                    ip=ip,
                    error_code=exc.code,
                    message=(
                        f"{exc}; temporary CO0 high was not allowed; pass "
                        "allow_temporary_co0_high=True to retry with CO0 high and "
                        "automatic restore"
                    ),
                )
            return self._assist_and_read(
                session,
                ip,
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
        cancellation: CancellationCheck,
        log: ProgressLogger,
    ) -> DeviceCurrentVersions:
        """临时置高 CO0 后读取版本，结束后始终尝试恢复。"""
        cancellation.raise_if_cancelled("version-assist")
        output = session.verification_output
        if output is None:
            raise DeviceControlError(
                "device session does not provide CO0 output control; refusing temporary CO0 high",
                stage="version-assist",
            )

        log.warning(
            "read failed; temporarily setting CO0 high to read versions; "
            "CO0 will be restored automatically"
        )
        session.acquire_upgrade_lock()
        co0_attempted = False
        primary_error: BaseException | None = None
        versions_result: VersionReadResult | None = None
        try:
            cancellation.raise_if_cancelled("version-assist")
            co0_attempted = True
            output.set_high()
            versions_result = self._read_versions_after_assist(session, cancellation)
            cancellation.raise_if_cancelled("version-assist")
        except BaseException as exc:
            primary_error = exc
            raise
        finally:
            restore_errors: list[str] = []
            if co0_attempted:
                try:
                    output.restore()
                except Exception as exc:
                    restore_errors.append(f"restoring CO0 failed: {exc}")
            if restore_errors:
                raise VerificationError(
                    "temporary CO0 restore failed: " + "; ".join(restore_errors),
                    stage="version-assist",
                ) from primary_error

        if versions_result is None:
            raise DeviceControlError(
                "temporary CO0 high did not produce a version snapshot",
                stage="version-assist",
            )
        log.info("temporary CO0 high finished and CO0 restored")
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
        """CO0 置高后轮询 SDK 版本，最后单独读取 Studio 版本并保留警告。"""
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


__all__ = [
    "CurrentVersionsCommand",
    "CurrentVersionsResult",
    "DeviceCurrentVersions",
]
