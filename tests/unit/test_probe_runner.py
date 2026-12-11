"""``xarm_upgrader.probes.runner`` 的单元测试。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from xarm_upgrader.domain.exceptions import ConfigurationError
from xarm_upgrader.probes.runner import (
    BOOT_ID_COMMAND,
    ForwardingSession,
    Step,
    close_session,
    error_details,
    read_boot_id,
    run_step,
    skipped_step,
)


def test_step_as_dict_is_stable() -> None:
    step = Step(
        "connect",
        True,
        required=False,
        detail={"ok": 1},
        duration_s=0.123456,
        skipped=False,
    )

    assert step.as_dict() == {
        "name": "connect",
        "ok": True,
        "required": False,
        "skipped": False,
        "duration_s": 0.123,
        "detail": {"ok": 1},
        "error": None,
    }


def test_error_details_prefers_stable_error_code() -> None:
    assert error_details(ConfigurationError("bad config")) == {
        "code": "CONFIGURATION_INVALID",
        "message": "bad config",
    }
    assert error_details(RuntimeError("boom")) == {
        "code": "RuntimeError",
        "message": "boom",
    }


def test_run_step_serializes_the_return_value() -> None:
    step = run_step("read", lambda: 7, serialize=lambda value: {"value": value})

    assert step.ok is True
    assert step.detail == {"value": 7}
    assert step.required is True
    assert step.duration_s >= 0


def _raise(exc: BaseException) -> Any:
    raise exc


def test_run_step_records_typed_and_untyped_failures() -> None:
    typed = run_step("typed", lambda: _raise(ConfigurationError("nope")))
    untyped = run_step("untyped", lambda: _raise(RuntimeError("x")))

    assert typed.ok is False and typed.error == {
        "code": "CONFIGURATION_INVALID",
        "message": "nope",
    }
    assert untyped.ok is False and untyped.error == {"code": "RuntimeError", "message": "x"}


def test_run_step_marks_serialization_failure() -> None:
    def broken(_: Any) -> Any:
        raise TypeError("cannot serialize")

    step = run_step("read", lambda: object(), serialize=broken)

    assert step.ok is False
    assert step.error is not None and step.error["code"] == "SERIALIZATION_ERROR"


def test_skipped_step_is_not_ok_and_not_attempted() -> None:
    step = skipped_step("read_versions", reason="connect failed", required=False)

    assert step.ok is False
    assert step.skipped is True
    assert step.required is False
    assert step.error == {
        "code": "SKIPPED",
        "message": "not attempted: connect failed",
    }


class _Session:
    def __init__(self, *, close_error: BaseException | None = None) -> None:
        self.closed = False
        self.close_error = close_error

    def close(self) -> None:
        self.closed = True
        if self.close_error is not None:
            raise self.close_error


def test_close_session_records_success() -> None:
    session = _Session()
    steps: list[Step] = []

    close_session(session, steps)

    assert session.closed is True
    assert [(step.name, step.ok, step.required) for step in steps] == [("close", True, True)]


def test_close_session_failure_is_optional() -> None:
    session = _Session(close_error=OSError("channel closed"))
    steps: list[Step] = []

    close_session(session, steps)

    assert steps[0].ok is False
    assert steps[0].required is False
    assert steps[0].error == {"code": "OSError", "message": "channel closed"}


def test_close_session_can_mark_success_optional() -> None:
    steps: list[Step] = []

    close_session(_Session(), steps, required_on_success=False)

    assert steps[0].required is False


class _CommandSession:
    def __init__(self, *, succeeded: bool, stdout: str = "") -> None:
        self.result = SimpleNamespace(succeeded=succeeded, stdout=stdout)
        self.commands: list[tuple[str, float]] = []

    def execute_command(self, command: str, *, timeout_s: float, sudo: bool = False) -> Any:
        del sudo
        self.commands.append((command, timeout_s))
        return self.result


def test_read_boot_id_returns_stripped_value() -> None:
    session = _CommandSession(succeeded=True, stdout=" boot-1 \n")

    assert read_boot_id(session, 5.0) == "boot-1"
    assert session.commands == [(BOOT_ID_COMMAND, 5.0)]


def test_read_boot_id_returns_none_on_failure_or_empty() -> None:
    assert read_boot_id(_CommandSession(succeeded=False), 5.0) is None
    assert read_boot_id(_CommandSession(succeeded=True, stdout="  "), 5.0) is None


class _Inner:
    def __init__(self) -> None:
        self.value = 3

    def read(self) -> int:
        return self.value


class _Wrapper(ForwardingSession):
    def read(self) -> int:
        return self._inner.read() + 1


def test_forwarding_session_delegates_unknown_attributes() -> None:
    wrapper = ForwardingSession(_Inner())

    assert wrapper.value == 3
    assert wrapper.read() == 3


def test_forwarding_session_allows_selective_override() -> None:
    wrapper = _Wrapper(_Inner())

    assert wrapper.read() == 4
    assert wrapper.value == 3
