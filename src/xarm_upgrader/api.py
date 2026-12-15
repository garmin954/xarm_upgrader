"""函数式 Python API：返回每台设备结果字典列表。

与状态化 ``XarmUpgrader`` 共用同一配置、目标、门禁、批次编排与日志能力；
本模块只是 ``run_upgrade()`` 调用的薄封装，不新增绕过路径。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from xarm_upgrader.config.loader import DEFAULT_CONFIG_PATH, load_config
from xarm_upgrader.config.targets import TargetPolicy
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.upgrader import LogSource, XarmUpgrader


def run_upgrade(
    config_path: str | Path = DEFAULT_CONFIG_PATH,
    *,
    ip: str | None = None,
    ip_file: str | Path | None = None,
    log: LogSource = None,
    cancellation: CancellationCheck | None = None,
    project_root: str | Path | None = None,
) -> list[dict[str, Any]]:
    """执行升级批次并返回每台设备一个结果 dict 的列表。

    支持需求中的两种调用方式：``run_upgrade()`` 读取配置默认 IP 文件，
    ``run_upgrade("upgrade_config.ini", ip="192.168.1.101")`` 只处理指定
    设备。单台设备失败写在对应字典中，不向外抛异常；批次开始前的配置或
    本地资源错误仍抛 ``UpgradeAbort`` 子类。

    每个设备字典由 ``DeviceUpgradeResult.to_dict()`` 生成，包含 IP、机械臂
    SN/机型、控制器 SN/机型、逐模块升级前后版本（Servo 额外包含逐轴版本）、
    结果、耗时与失败原因。
    """
    config = load_config(config_path, project_root=project_root)
    ips, target_file = TargetPolicy(config).cli_upgrade_sources(
        ip if ip else None,
        ip_file,
    )
    upgrader = XarmUpgrader(
        ips=ips,
        config=config,
        log=log,
        ip_file=target_file,
    )
    return upgrader.run(cancellation=cancellation).to_device_dicts()


__all__ = ["run_upgrade"]
