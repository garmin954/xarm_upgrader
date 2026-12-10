"""把报告与计划中已计算的诊断信息投影成日志行。

升级流程已经生成 ``InstallReport`` / ``UpgradePlan`` / ``Package``，但日志
过去只消费其中极少字段。本模块集中决定“哪些字段值得记录、用什么文本”；
调用方只负责在正确的模块上下文里输出。

这里不决定日志级别，也不持有 logger：返回的每一行都由调用方用
``ProgressReporter.for_device(ip, item)`` 输出。这样投影规则可以独立测试，
调用方也不需要知道日志落点。
"""

from __future__ import annotations

from xarm_upgrader.domain.models.packages import Package
from xarm_upgrader.domain.models.upgrade import InstallReport


def package_selection_line(package: Package) -> str:
    """计划阶段选中包的一行摘要：路径、大小、SHA256。"""
    size_mb = None if package.size_bytes is None else package.size_bytes / (1024 * 1024)
    size = "-" if size_mb is None else f"{size_mb:.1f} MB"
    return f"package selected: {package.path} ({size}, sha256={package.sha256 or '-'})"


def plan_note_lines(notes: tuple[str, ...]) -> tuple[str, ...]:
    """计划 notes 记录选包依据，例如包成员数、关键文件或精确版本匹配。"""
    return tuple(f"plan note: {note}" for note in notes)


def install_report_lines(report: InstallReport) -> tuple[str, ...]:
    """把安装报告的步骤、失败步骤与 warnings 投影成日志行。

    ``output_tail`` 由 ``DeviceUpgradeRunner`` 单独输出，不在这里重复。
    """
    lines: list[str] = []
    for step in report.steps:
        status = "ok" if step.succeeded else "FAILED"
        exit_status = "-" if step.exit_status is None else str(step.exit_status)
        detail = f": {step.message}" if step.message else ""
        lines.append(f"step {step.name}: exit={exit_status} {status}{detail}")
    if report.failure_step is not None:
        lines.append(f"failure_step: {report.failure_step}")
    for warning in report.warnings:
        lines.append(f"report warning: {warning}")
    return tuple(lines)


__all__ = ["install_report_lines", "package_selection_line", "plan_note_lines"]
