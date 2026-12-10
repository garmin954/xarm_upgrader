"""``application/report_projection`` 的纯投影测试。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from xarm_upgrader.application.report_projection import (
    install_report_lines,
    package_selection_line,
    plan_note_lines,
)
from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport, InstallStep
from xarm_upgrader.domain.models.version import Version


def _package(*, sha256: str | None = "a" * 64, size_bytes: int | None = 2 * 1024 * 1024) -> Package:
    return Package(
        item=UpgradeItemType.FIRMWARE,
        version=Version.parse("2.8.2"),
        path=Path("packages/firmware.bin"),
        sha256=sha256,
        size_bytes=size_bytes,
    )


def test_package_selection_line_includes_path_size_and_sha() -> None:
    line = package_selection_line(_package())

    assert line == (
        f"package selected: {Path('packages/firmware.bin')} (2.0 MB, sha256={'a' * 64})"
    )


def test_package_selection_line_handles_missing_metadata() -> None:
    line = package_selection_line(_package(sha256=None, size_bytes=None))

    assert line.endswith("(-, sha256=-)")


def test_plan_notes_are_prefixed_for_grep() -> None:
    assert plan_note_lines(("firmware: 3 members", "servo: exact match")) == (
        "plan note: firmware: 3 members",
        "plan note: servo: exact match",
    )


def test_install_report_lines_include_steps_failure_and_warnings() -> None:
    now = datetime.now(timezone.utc)
    report = InstallReport(
        item=UpgradeItemType.FIRMWARE,
        started_at=now,
        finished_at=now,
        package_path=Path("firmware.bin"),
        steps=(
            InstallStep(name="upload_package", exit_status=0, message="firmware.bin"),
            InstallStep(name="run_install", exit_status=1, succeeded=False, message="boom"),
        ),
        failure_step="run_install",
        error_code=ErrorCode.REMOTE_COMMAND_FAILED,
        warnings=("version is confirmed after reboot",),
    )

    assert install_report_lines(report) == (
        "step upload_package: exit=0 ok: firmware.bin",
        "step run_install: exit=1 FAILED: boom",
        "failure_step: run_install",
        "report warning: version is confirmed after reboot",
    )


def test_install_report_lines_handle_a_report_without_steps() -> None:
    now = datetime.now(timezone.utc)
    report = InstallReport(
        item=UpgradeItemType.FIRMWARE,
        started_at=now,
        finished_at=now,
        package_path=Path("firmware.bin"),
    )

    assert install_report_lines(report) == ()
