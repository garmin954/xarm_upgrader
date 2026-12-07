"""用真机归档输出回放 ``flash.py`` 的结果判定（H21）。

固件来自 2026-12-04 H18 单轴烧写与 2026-12-07 PWR 应急恢复的原始
``output_tail``，只保留最后 20 行；不含凭证或私钥。

真机失败现场（2026-12-04 全轴烧写）退出码为 0 但输出
``ALL_SUCCEED_FLAG:F``，因此“退出码 0”本身不能作为成功判据。
"""

from __future__ import annotations

from pathlib import Path

from xarm_upgrader.domain.enums.errors import ErrorCode
from xarm_upgrader.domain.models.commands import RemoteCommandResult
from xarm_upgrader.upgrades.drivers.flash_tool import (
    FlagState,
    evaluate_flash_output,
)

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "flash_output"


def _real_result(name: str, *, exit_status: int = 0) -> RemoteCommandResult:
    """把归档输出放进 stderr，模拟 ymodem 的 INFO 日志通道。"""
    return RemoteCommandResult(
        exit_status,
        stdout="",
        stderr=(FIXTURE_DIR / name).read_text(encoding="utf-8"),
    )


def test_real_servo_axis1_success_output_is_accepted() -> None:
    """真机 axis 1 成功输出：T + SINGLE T,1 判定为成功。"""
    verdict = evaluate_flash_output(_real_result("servo_axis1_success.txt"))

    assert verdict.succeeded is True
    assert verdict.flag is FlagState.TRUE
    assert verdict.single == ((1, True),)
    assert verdict.reason is None


def test_real_pwr_board11_success_output_is_accepted() -> None:
    """真机 PWR 成功输出：``flash.py`` 把板号 11 显示为 1。"""
    verdict = evaluate_flash_output(_real_result("pwr_board11_success.txt"))

    assert verdict.succeeded is True
    assert verdict.flag is FlagState.TRUE
    assert verdict.single == ((1, True),)


def test_exit_zero_with_false_flag_is_still_failure() -> None:
    """H21 核心：退出码 0 但 ``ALL_SUCCEED_FLAG:F`` 必须判失败。"""
    output = (
        "2026-12-04 16:22:37,000 - ERROR - [JointUpgrade] upgrade timeout, "
        "servo_id=2, error_code=2\n"
        "2026-12-04 16:22:37,000 - INFO - [JointUpgrade][Multi][Servo-2] "
        "upgrade finish, ret=False\n"
        "2026-12-04 16:22:37,000 - INFO - [JointUpgrade] SINGLE_SUCCEED_FLAG:F,2,\n"
        "2026-12-04 16:22:37,000 - INFO - [JointUpgrade][Multi] multi upgrade "
        "finish, success=False\n"
        "2026-12-04 16:22:37,000 - INFO - [JointUpgrade] joint upgrade thread over\n"
        "2026-12-04 16:22:37,000 - INFO - [JointUpgrade] ALL_SUCCEED_FLAG:F\n"
    )

    verdict = evaluate_flash_output(RemoteCommandResult(0, stdout="", stderr=output))

    assert verdict.succeeded is False
    assert verdict.flag is FlagState.FALSE
    assert verdict.single == ((2, False),)
    assert verdict.error_code is ErrorCode.FLASH_PROTOCOL_FAILED
    assert verdict.reason is not None
    assert "ALL_SUCCEED_FLAG:F reported" in verdict.reason
    assert "SINGLE_SUCCEED_FLAG" in verdict.reason


def test_real_success_output_with_nonzero_exit_is_failure() -> None:
    """双判据：真实 T 输出也必须同时满足退出码 0。"""
    verdict = evaluate_flash_output(_real_result("servo_axis1_success.txt", exit_status=1))

    assert verdict.succeeded is False
    assert verdict.flag is FlagState.TRUE
    assert "exited with status 1" in (verdict.reason or "")


def test_marker_on_stdout_and_stderr_is_parsed() -> None:
    """真实探针把标记写 stderr、把返回值写 stdout；两路都要参与解析。"""
    result = RemoteCommandResult(
        0,
        stdout="PROBE_RET: False\n",
        stderr=(
            "ERROR:flash:servoids is empty\n"
            "INFO:flash:[JointUpgrade] joint upgrade thread over\n"
            "INFO:flash:[JointUpgrade] ALL_SUCCEED_FLAG:F\n"
        ),
    )

    verdict = evaluate_flash_output(result)

    assert verdict.succeeded is False
    assert verdict.flag is FlagState.FALSE
