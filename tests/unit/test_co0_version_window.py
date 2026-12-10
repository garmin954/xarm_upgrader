"""``Co0VersionWindow`` 的单元测试（不连接真机）。

覆盖窗口的四个安全不变量：置高、可选 reopen、轮询重试/超时、必定恢复；
同时确认非 ``UpgradeError`` 异常不会被窗口吞掉。
"""

from __future__ import annotations

import pytest

from xarm_upgrader.application.co0_version_window import Co0VersionWindow
from xarm_upgrader.domain.exceptions import (
    DeviceReadError,
    UpgradeCancelled,
    UpgradeError,
    VerificationError,
)
from xarm_upgrader.domain.models.device import AxisVersion, DeviceVersions
from xarm_upgrader.domain.models.version import Version


def _versions() -> DeviceVersions:
    return DeviceVersions(
        servo=(AxisVersion(axis=1, version=Version.parse("5.0.19")),),
    )


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeOutput:
    """记录 CO0 调用顺序；可注入置高/reopen/恢复失败。"""

    def __init__(
        self,
        *,
        set_error: Exception | None = None,
        reopen_error: Exception | None = None,
        restore_error: Exception | None = None,
    ) -> None:
        self.calls: list[str] = []
        self._set_error = set_error
        self._reopen_error = reopen_error
        self._restore_error = restore_error

    def set_high(self) -> None:
        self.calls.append("set_high")
        if self._set_error is not None:
            raise self._set_error

    def reopen(self) -> None:
        self.calls.append("reopen")
        if self._reopen_error is not None:
            raise self._reopen_error

    def restore(self) -> None:
        self.calls.append("restore")
        if self._restore_error is not None:
            raise self._restore_error


class ScriptedReader:
    """按脚本依次返回版本或抛错；记录调用次数。"""

    def __init__(self, *outcomes: DeviceVersions | DeviceReadError) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0

    def __call__(self) -> DeviceVersions:
        self.calls += 1
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, DeviceReadError):
            raise outcome
        return outcome


class AlwaysFailingReader:
    def __init__(self, error: DeviceReadError) -> None:
        self._error = error
        self.calls = 0

    def __call__(self) -> DeviceVersions:
        self.calls += 1
        raise self._error


def test_enter_sets_high_and_exit_restores() -> None:
    reader = ScriptedReader(_versions())
    output = FakeOutput()

    with Co0VersionWindow(reader, output) as window:
        versions = window.read()

    assert versions == _versions()
    assert reader.calls == 1
    assert output.calls == ["set_high", "restore"]


def test_read_retries_until_success() -> None:
    clock = FakeClock()
    reader = ScriptedReader(DeviceReadError("code 10"), _versions())
    output = FakeOutput()

    with Co0VersionWindow(
        reader,
        output,
        clock=clock,
        sleep=clock.sleep,
        timeout_s=1.0,
        poll_s=0.1,
    ) as window:
        assert window.read() == _versions()

    assert reader.calls == 2
    assert clock.sleeps == [0.1]
    assert output.calls == ["set_high", "restore"]


def test_timeout_raises_last_error_and_restores() -> None:
    clock = FakeClock()
    error = DeviceReadError("still unreadable", stage="sdk")
    reader = AlwaysFailingReader(error)
    output = FakeOutput()
    retries: list[UpgradeError] = []

    with (
        pytest.raises(DeviceReadError) as excinfo,
        Co0VersionWindow(
            reader,
            output,
            clock=clock,
            sleep=clock.sleep,
            timeout_s=0.05,
            poll_s=0.01,
            on_retry=retries.append,
        ) as window,
    ):
        window.read()

    assert excinfo.value is error
    assert len(retries) == reader.calls
    assert clock.sleeps
    assert output.calls == ["set_high", "restore"]


def test_set_high_failure_still_restores() -> None:
    reader = ScriptedReader(_versions())
    output = FakeOutput(set_error=DeviceReadError("cannot set CO0", stage="co0"))

    with (
        pytest.raises(DeviceReadError, match="cannot set CO0"),
        Co0VersionWindow(reader, output),
    ):
        pass

    assert reader.calls == 0
    assert output.calls == ["set_high", "restore"]


def test_reopen_delegates_and_still_restores() -> None:
    reader = ScriptedReader()
    output = FakeOutput()

    with Co0VersionWindow(reader, output) as window:
        window.reopen()

    assert reader.calls == 0
    assert output.calls == ["set_high", "reopen", "restore"]


def test_reopen_failure_still_restores() -> None:
    reader = ScriptedReader()
    output = FakeOutput(reopen_error=DeviceReadError("cannot reopen", stage="co0"))

    with (
        pytest.raises(DeviceReadError, match="cannot reopen"),
        Co0VersionWindow(reader, output) as window,
    ):
        window.reopen()

    assert output.calls == ["set_high", "reopen", "restore"]


def test_restore_failure_propagates() -> None:
    reader = ScriptedReader(_versions())
    output = FakeOutput(restore_error=VerificationError("CO0 could not be restored", stage="co0"))

    with (
        pytest.raises(VerificationError, match="could not be restored"),
        Co0VersionWindow(reader, output) as window,
    ):
        window.read()

    assert output.calls == ["set_high", "restore"]


def test_non_upgrade_exception_propagates_and_restores() -> None:
    def read() -> DeviceVersions:
        raise RuntimeError("unexpected reader failure")

    output = FakeOutput()

    with (
        pytest.raises(RuntimeError, match="unexpected reader failure"),
        Co0VersionWindow(read, output) as window,
    ):
        window.read()

    assert output.calls == ["set_high", "restore"]


def test_cancellation_is_not_retried_and_restores() -> None:
    """取消不是版本读取错误：不得在 CO0 窗口内重试到超时。"""
    clock = FakeClock()
    output = FakeOutput()

    def read() -> DeviceVersions:
        raise UpgradeCancelled("operator pressed Ctrl+C", stage="verification")

    with (
        pytest.raises(UpgradeCancelled),
        Co0VersionWindow(
            read,
            output,
            clock=clock,
            sleep=clock.sleep,
            timeout_s=30.0,
            poll_s=0.5,
        ) as window,
    ):
        window.read()

    assert clock.sleeps == []
    assert output.calls == ["set_high", "restore"]
