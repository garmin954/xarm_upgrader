"""``collect_output_tail`` 的截断、脱敏与边界测试。"""

from __future__ import annotations

from xarm_upgrader.infrastructure.ssh.output import (
    MAX_OUTPUT_LINE_CHARS,
    collect_output_tail,
)


def test_keeps_only_the_last_non_empty_lines() -> None:
    text = "\n".join(["first", "", "  ", "second", "third"])

    assert collect_output_tail(text, limit=2) == ("second", "third")


def test_preserves_leading_whitespace() -> None:
    """缩进行是脚本输出的一部分，不能全部 strip 掉。"""
    assert collect_output_tail("  Programming\n") == ("  Programming",)


def test_combines_stdout_stderr_and_log_in_order() -> None:
    assert collect_output_tail("a", "b", "c") == ("a", "b", "c")


def test_redacts_credentials() -> None:
    tail = collect_output_tail("password=hunter2", "Authorization: Bearer abc")

    assert tail[0] == "password=***"
    assert "abc" not in tail[1]


def test_clips_a_single_long_line() -> None:
    tail = collect_output_tail("x" * (MAX_OUTPUT_LINE_CHARS + 100))

    assert len(tail[0]) == MAX_OUTPUT_LINE_CHARS + 3
    assert tail[0].endswith("...")


def test_empty_input_returns_empty_tuple() -> None:
    assert collect_output_tail("", None) == ()  # type: ignore[arg-type]
