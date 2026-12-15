"""把 ``xarm-batch-upgrader`` 当作 Python SDK 使用的完整示例。

安装到宿主项目（推荐带 ``device`` 额外依赖）：

```bash
python -m pip install "/path/to/xarm-batch-upgrader[device]"
```

如果宿主用 ``pyproject.toml`` 管理依赖：

```toml
[project]
dependencies = [
    "xarm-batch-upgrader @ file:///path/to/xarm-batch-upgrader",
]
```

或使用本地可编辑安装：``python -m pip install -e ".[device]"``。

运行示例：

```bash
# 只做本地资源预检，不连接设备
python examples/library_usage.py --config upgrade_config.ini --check

# 升级一台控制器
python examples/library_usage.py --config upgrade_config.ini --ip 192.168.1.101

# 升级 IP 文件中的全部控制器
python examples/library_usage.py --config upgrade_config.ini --ip-file ips.txt
```

示例覆盖：加载配置、本地预检、``XarmUpgrader.run()``、宿主自己的取消令牌、
Ctrl+C 处理器、结果检查与退出码映射。设备连接、身份校验、包校验、写操作
门禁仍由 SDK 内部完成，示例不绕过任何一步。
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from pathlib import Path

from xarm_upgrader import XarmUpgrader
from xarm_upgrader.application.cancellation_service import (
    CancellationService,
    CancellationToken,
)
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.exceptions import UpgradeAbort
from xarm_upgrader.domain.models.results import BatchResult, DeviceUpgradeResult
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.exit_codes import (
    ExitCode,
    exit_code_for_batch,
    exit_code_for_error,
)

LOGGER = logging.getLogger("host-app.xarm")


def report_batch(result: BatchResult) -> None:
    """把 SDK 返回的不可变结果投影到宿主自己的日志。"""
    duration = "-" if result.duration_s is None else f"{result.duration_s:.1f}s"
    LOGGER.info(
        "batch: succeeded=%s cancelled=%s devices=%d duration=%s",
        result.succeeded,
        result.cancelled,
        len(result.devices),
        duration,
    )
    for device in result.devices:
        _report_device(device)


def _report_device(device: DeviceUpgradeResult) -> None:
    LOGGER.info("%s: %s", device.ip, device.state.value)
    for module in device.modules:
        LOGGER.info(
            "  %-8s %-9s %s -> %s verified=%s %s",
            module.item.value,
            module.state.value,
            _version(module.current_version),
            _version(module.target_version),
            _version(module.verified_version),
            "" if module.error_code is None else f"[{module.error_code.value}]",
        )
    if device.message:
        LOGGER.info("  reason: %s", device.message)


def _version(version: Version | None) -> str:
    return "-" if version is None else version.normalized


def _run_upgrade(
    config_path: Path,
    ips: Sequence[str],
    ip_file: str | None,
    token: CancellationToken,
) -> BatchResult:
    config = load_config(config_path)
    # XarmUpgrader.run() 内部还会再做一次本地资源预检；这里复用已加载的配置，
    # 避免宿主重复解析同一个 ini。
    return XarmUpgrader(
        ips=ips or None,
        config=config,
        ip_file=ip_file,
        # log=... 可注入宿主自己的进度实现或日志目录；缺省写入包 logger，
        # 由宿主通过 logging.basicConfig() 配置的 handler 接收。
    ).run(cancellation=token)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Use xarm-batch-upgrader as an SDK")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--ip", action="append", default=[], metavar="IP")
    parser.add_argument("--ip-file", metavar="PATH")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] [%(levelname)s] %(message)s",
    )

    try:
        if args.check:
            config = load_config(args.config)
            report = PreflightService().validate_local_resources(config)
            LOGGER.info("local resources OK: %d paths checked", len(report.checked))
            for warning in report.warnings:
                LOGGER.warning("%s", warning)
            return int(ExitCode.SUCCESS)

        if not args.ip and not args.ip_file:
            parser.error("--ip or --ip-file is required unless --check is used")

        # 取消令牌属于宿主：服务/桌面程序从自己的取消入口调用
        # token.cancel("operator requested cancellation")；工具只在安全边界读取它。
        token = CancellationToken()

        # 本示例是 CLI，直接复用 SDK 的 SIGINT 处理器：按下 Ctrl+C 会立即打印
        # “等待当前步骤完成”，然后在下一次安全边界停止，不会强杀远端烧写。
        # 非 CLI 宿主不要安装它，避免与宿主自己的信号处理冲突。
        with CancellationService(token).install_sigint_handler():
            result = _run_upgrade(
                args.config,
                args.ip,
                args.ip_file,
                token,
            )
    except UpgradeAbort as exc:
        # 配置/本地资源错误会在批次开始前抛出；单台设备的失败不会抛异常，
        # 而是记录在 BatchResult.devices 里。
        LOGGER.error("upgrade aborted: [%s] %s", exc.code.value, exc)
        return int(exit_code_for_error(exc))

    report_batch(result)
    return int(exit_code_for_batch(result))


if __name__ == "__main__":
    raise SystemExit(main())
