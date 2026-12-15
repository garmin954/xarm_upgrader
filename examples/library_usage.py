"""把 ``xarm-batch-upgrader`` 当作 Python SDK 使用的 ``run()`` 示例。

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

本示例不使用命令行参数；运行前直接修改下方常量，然后执行：

```bash
python examples/library_usage.py
```

示例只演示 ``XarmUpgrader.run()``：构造门面、执行串行升级批次、检查结果与
退出码映射。设备连接、身份校验、包校验、写操作门禁与设备锁仍由 SDK 内部
完成，示例不绕过任何一步。
"""

from __future__ import annotations

import logging
from pathlib import Path
from pprint import pprint

from xarm_upgrader import XarmUpgrader, __version__
from xarm_upgrader.exit_codes import exit_code_for_batch, exit_code_for_error
from xarm_upgrader.results import (
    BatchResult,
    DeviceUpgradeResult,
    UpgradeAbort,
    Version,
)

LOGGER = logging.getLogger("host-app.xarm")

#: 运行示例前按现场情况修改这些常量。
PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = PROJECT_ROOT / "upgrade_config.ini"
LOG_DIR = PROJECT_ROOT / "log"
TARGET_IPS = ("192.168.1.76",)


def report_batch(result: BatchResult) -> None:
    """把 SDK 返回的不可变批次结果投影到宿主自己的日志。"""
    duration = "-" if result.duration_s is None else f"{result.duration_s:.1f}s"
    print("------------------------------------------------------")

    LOGGER.info(
        "batch: succeeded=%s cancelled=%s devices=%d successful=%d failed=%d duration=%s",
        result.succeeded,
        result.cancelled,
        len(result.devices),
        len(result.successful_devices),
        len(result.failed_devices),
        duration,
    )
    for device in result.devices:
        _report_device(device)
    for warning in result.warnings:
        LOGGER.warning("batch warning: %s", warning)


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


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] [%(levelname)s] %(message)s",
    )
    LOGGER.info("xarm-batch-upgrader version: %s", __version__)

    try:
        upgrader = XarmUpgrader(
            ips=TARGET_IPS,
            config=CONFIG_PATH,
            log=LOG_DIR,
        )

        # upgrader.add_ip("192.168.1.86")
        print("------ get_target_versions ---------")

        target_v = upgrader.get_target_versions()
        pprint(target_v)

        print("------ get_current_versions ---------")
        current_v = upgrader.get_current_versions(
            allow_temporary_co0_high=True,  # 默认只读；读取失败时临时置高 CO0 并自动恢复
        )
        for device in current_v.devices:
            if device.versions is None:
                print(device.ip, device.error_code, device.message)
                continue
            versions = device.versions
            print(
                device.ip,
                versions.firmware,
                versions.studio,
                [item.version.raw for item in versions.servo],
                versions.end_io,
                versions.safe,
                versions.pwr,
                device.temporary_enable_used,
            )

        print("------ get_config_items ---------")

        items = upgrader.get_config_items()
        print(items["common"]["retry"])

        return 0
        result = upgrader.run()
    except UpgradeAbort as exc:
        # 配置/本地资源错误会在批次开始前抛出；单台设备的失败不会抛异常，
        # 而是记录在返回的 BatchResult 里。
        LOGGER.error("upgrade aborted: [%s] %s", exc.code.value, exc)
        return int(exit_code_for_error(exc))

    report_batch(result)
    return int(exit_code_for_batch(result))


if __name__ == "__main__":
    raise SystemExit(main())
