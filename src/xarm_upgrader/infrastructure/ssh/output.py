"""远端命令输出的截断与脱敏。

升级模块会执行远端脚本，脚本输出可能很长（YMODEM 每包一行）。报告和日志
只需要最后若干行用于诊断，同时必须脱敏后才能落盘。本模块提供唯一的截断
规则，避免固件、Studio、驱动各自实现一套。
"""

from __future__ import annotations

from xarm_upgrader.infrastructure.logging.redaction import redact_text

#: 默认保留的输出行数；与 ``flash.py`` 报告的 ``output_tail`` 保持一致。
OUTPUT_TAIL_LINES = 20
#: 单行最大字符数；远端脚本可能输出超长行，避免日志被单行撑爆。
MAX_OUTPUT_LINE_CHARS = 500


def collect_output_tail(*texts: str, limit: int = OUTPUT_TAIL_LINES) -> tuple[str, ...]:
    """按出现顺序保留最后 ``limit`` 行非空输出，并逐行脱敏。

    ``texts`` 可以是 stdout、stderr 或远端日志文件内容；空值和纯空白行会被
    忽略。保留行内前导空白，便于查看脚本的缩进输出；单行超过
    ``MAX_OUTPUT_LINE_CHARS`` 时截断并加省略号。
    """
    lines = [line.rstrip() for text in texts for line in (text or "").splitlines() if line.strip()]
    return tuple(redact_text(_clip(line)) for line in lines[-limit:])


def _clip(line: str) -> str:
    if len(line) <= MAX_OUTPUT_LINE_CHARS:
        return line
    return line[:MAX_OUTPUT_LINE_CHARS] + "..."


__all__ = ["MAX_OUTPUT_LINE_CHARS", "OUTPUT_TAIL_LINES", "collect_output_tail"]
