"""把 ``xarm-upgrader`` 当作 Python SDK 使用的示例。

安装到宿主项目（推荐带 ``device`` 额外依赖）：

```bash
python -m pip install "xarm-upgrader[device] @ git+https://github.com/garmin954/xarm_upgrader.git@main"
```

如果宿主用 ``pyproject.toml`` 管理依赖：

```toml
[project]
dependencies = [
    "xarm-upgrader[device] @ git+https://github.com/garmin954/xarm_upgrader.git@main",
]
```

或使用本地可编辑安装：``python -m pip install -e ".[device]"``。

本示例不使用命令行参数；运行前直接修改下方常量，然后执行：

```bash
python examples/library_usage.py
```

示例演示状态化门面 ``XarmUpgrader``：读取目标版本与当前版本、执行串行升级
批次、输出设备身份与 Servo 逐轴前后版本、投影为每台设备的结果字典，并复位
退出码映射。主函数末尾的注释给出等价的函数式 ``run_upgrade()`` 调用；两种
入口都只执行一次升级。设备连接、身份校验、包校验、写操作门禁与设备锁仍由
SDK 内部完成，示例不绕过任何一步。
"""

from __future__ import annotations

import logging
from pathlib import Path
from pprint import pprint

from xarm_upgrader import XarmUpgrader, __version__
from xarm_upgrader.exit_codes import exit_code_for_batch, exit_code_for_error
from xarm_upgrader.results import (
    AxisVersion,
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
    """把 SDK 返回的不可变批次结果写入宿主自己的日志。"""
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
    LOGGER.info(
        "%s: %s arm_sn=%s arm_model=%s xarm_type=%s controller_sn=%s duration=%s",
        device.ip,
        device.state.value,
        device.arm_sn or "-",
        "-" if device.arm_model is None else device.arm_model.value,
        device.xarm_type or "-",
        device.controller_sn or "-",
        "-" if device.duration_s is None else f"{device.duration_s:.1f}s",
    )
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
        if module.current_axis_versions or module.verified_axis_versions:
            LOGGER.info(
                "    axes before=%s after=%s",
                _axis_versions(module.current_axis_versions),
                _axis_versions(module.verified_axis_versions),
            )
    if device.error_code is not None:
        LOGGER.info("  error_code: %s", device.error_code.value)
    if device.message:
        LOGGER.info("  reason: %s", device.message)


def _version(version: Version | None) -> str:
    return "-" if version is None else version.normalized


def _axis_versions(axes: tuple[AxisVersion, ...]) -> str:
    if not axes:
        return "-"
    return ", ".join(f"axis {axis.axis}={axis.version.normalized}" for axis in axes)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] [%(levelname)s] %(message)s",
    )
    LOGGER.info("xarm-upgrader version: %s", __version__)

    try:
        upgrader = XarmUpgrader(
            ips=TARGET_IPS,
            config=CONFIG_PATH,
            log=LOG_DIR,
        )

        upgrader.add_ip("192.168.1.86")
        print("------ get_target_versions ---------")

        target_v = upgrader.get_target_versions()
        pprint(target_v)

        print("------ get_current_versions ---------")
        current_v = upgrader.get_current_versions(
            # 默认只读；只有完成现场安全确认后才可传 True（失败时临时置高 CO0 并自动恢复）
            allow_temporary_co0_high=False,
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

        batch = upgrader.run()
    except UpgradeAbort as exc:
        # 配置/本地资源错误会在批次开始前抛出；单台设备的失败不会抛异常，
        # 而是记录在返回的 BatchResult 里。
        LOGGER.error("upgrade aborted: [%s] %s", exc.code.value, exc)
        return int(exit_code_for_error(exc))

    report_batch(batch)

    # 每台设备结果字典列表（含身份、逐模块前后版本与 Servo 逐轴版本）。
    device_dicts = batch.to_device_dicts()
    for record in device_dicts:
        print(
            "--------",
            record["ip"],
            record["arm_sn"],
            record["arm_model"],
            record["xarm_type"],
            record["controller_sn"],
            record["state"],
            record["duration_s"],
        )

    # 等价函数式入口（只需结果字典列表时可直接使用，二选一，避免重复升级）：
    # from xarm_upgrader import run_upgrade
    # device_dicts = run_upgrade(CONFIG_PATH, ip=TARGET_IPS[0], log=LOG_DIR)

    return int(exit_code_for_batch(batch))


if __name__ == "__main__":
    raise SystemExit(main())
