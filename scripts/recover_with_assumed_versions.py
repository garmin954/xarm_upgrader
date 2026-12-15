"""临时恢复入口：用操作员给定的当前版本代替 ``get_servo_version`` / 末端读取。

背景（2026-12-10）：控制器 state=4 时 ``get_servo_version`` 与
``get_tgpio_version`` 返回 code 10，生产预检无法读取版本，恢复脚本在
``PreflightService`` 阶段被阻断。本脚本是**临时恢复工具**，不是生产路径：

* 只用于已确认当前版本、但设备因未使能/通信异常读不到版本的现场；
* 当前版本由操作员显式给出（servo 5.0.18 / end_io 3.1.6），脚本不猜测；
* 身份、架构、机型、控制器型号、包 SHA 和同 major 校验仍然执行；
* Servo 仍要求 ControllerFlashTool 的断使能门禁；只有显式
  ``--assume-motors-disabled`` 且控制器 state=4 时，才把不可读的使能状态
  当作“全部断使能”；
* 复检使用同一组假设版本，因此会在“当前 5.0.18/3.1.6 vs 目标
  5.0.19/3.1.7”处报 FAILED；脚本以模块是否 ``INSTALLED`` 判断烧写是否完成，
  不把假设版本当作真实复检结果。

用法::

    python scripts/recover_with_assumed_versions.py \\
        --ip 192.168.1.76 \\
        --module servo --current-version 5.0.18 \\
        --assume-motors-disabled --ack-recovery

    python scripts/recover_with_assumed_versions.py \\
        --ip 192.168.1.76 \\
        --module end_io --current-version 3.1.6 --ack-recovery

退出码：模块 ``INSTALLED`` 为 0；未安装为 1；参数/依赖错误为 2。
"""

from __future__ import annotations

import argparse
import contextlib
import sys
from dataclasses import replace
from pathlib import Path

from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.config.loader import load_config_text
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import ModuleState
from xarm_upgrader.domain.exceptions import UpgradeError, VersionParseError
from xarm_upgrader.domain.models.device import AxisVersion, DeviceInfo, DeviceVersions
from xarm_upgrader.domain.models.results import BatchResult
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.exit_codes import ExitCode
from xarm_upgrader.infrastructure.logging import logging_run
from xarm_upgrader.operations import build_xarm_upgrader
from xarm_upgrader.probes.runner import ForwardingSession

#: 模块 -> 脚本内置恢复配置；修改目标版本或路径时直接改这里。
INLINE_CONFIG_BY_MODULE: dict[UpgradeItemType, str] = {
    UpgradeItemType.SERVO: """
[common]
ip_file = ips.txt
items = servo
allow_arm_models = XF1305
reboot_wait_s = 180
connect_timeout_s = 10
command_timeout_s = 180
retry = 1
flash_retry = 0
log_dir = log

[Paths]
package_root = packages
flash_tool_dir = tools

[Versions]
firmware_xarm = 2.8.2
studio_xarm = 2.8.0
servo_1305 = 5.0.16
end_io_1305 = 3.1.7
safe_mini = 5.5.4
pwr_mini = 5.5.4
""",
    UpgradeItemType.END_IO: """
[common]
ip_file = ips.txt
items = end_io
allow_arm_models = XF1305
reboot_wait_s = 180
connect_timeout_s = 10
command_timeout_s = 180
retry = 1
flash_retry = 0
log_dir = log

[Paths]
package_root = packages
flash_tool_dir = tools

[Versions]
firmware_xarm = 2.8.0
studio_xarm = 2.8.0
servo_1305 = 5.0.19
end_io_1305 = 3.1.7
safe_mini = 5.5.4
pwr_mini = 5.5.4
""",
}

_SCRIPT_PATH = Path(__file__).resolve()
_PROJECT_ROOT = _SCRIPT_PATH.parents[1]


def _load_config(module: UpgradeItemType) -> AppConfig:
    """加载指定模块的内联配置。"""
    return load_config_text(
        INLINE_CONFIG_BY_MODULE[module],
        source=_SCRIPT_PATH,
        project_root=_PROJECT_ROOT,
    )


class AssumedVersionSession(ForwardingSession):
    """把版本读取替换为操作员给定值的会话代理；其余操作全部委托。"""

    def __init__(
        self,
        inner: DeviceSession,
        *,
        module: UpgradeItemType,
        current_version: Version,
        assume_motors_disabled: bool,
    ) -> None:
        super().__init__(inner)
        self._module = module
        self._current_version = current_version
        self._assume_motors_disabled = assume_motors_disabled
        self._identity: DeviceInfo | None = None

    def read_identity(self) -> DeviceInfo:
        """缓存身份，供假设版本构造逐轴 servo 版本。"""
        self._identity = self._inner.read_identity()
        return self._identity

    def read_versions(self) -> DeviceVersions:
        """返回操作员给定的版本，不调用 SDK 版本接口。"""
        return self._assumed_versions()

    def read_strict_versions(self) -> DeviceVersions:
        """复检也使用假设版本；结果会如实显示与目标不一致。"""
        return self._assumed_versions()

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        """仅在控制器 state=4 时允许把不可读的使能状态当作全部断使能。

        state=4 表示控制器未使能；其它状态下不猜，交给原会话读取或阻断。
        """
        if self._assume_motors_disabled and self._controller_state() == 4:
            return (False,) * self._axis_count()
        return self._inner.read_motor_enable_states()

    def _assumed_versions(self) -> DeviceVersions:
        if self._module is UpgradeItemType.SERVO:
            count = self._axis_count()
            axes = tuple(
                AxisVersion(axis=axis, version=self._current_version)
                for axis in range(1, count + 1)
            )
            return DeviceVersions(servo=axes)
        if self._module is UpgradeItemType.END_IO:
            return DeviceVersions(end_io=self._current_version)
        raise UpgradeError(
            f"assumed versions are not supported for module {self._module.value}",
            stage="recovery",
        )

    def _axis_count(self) -> int:
        if self._identity is None:
            self._identity = self._inner.read_identity()
        return self._identity.axis_count

    def _controller_state(self) -> int | None:
        """读取 SDK 的 state 属性；只用于判断是否允许断使能假设。"""
        sdk = getattr(self._inner, "_sdk", None)
        value = getattr(sdk, "state", None) if sdk is not None else None
        return value if isinstance(value, int) else None


class AssumedVersionFactory:
    """把每个真实会话包成假设版本会话。"""

    def __init__(
        self,
        *,
        module: UpgradeItemType,
        current_version: Version,
        assume_motors_disabled: bool,
    ) -> None:
        self._inner = XArmControllerFactory()
        self._module = module
        self._current_version = current_version
        self._assume_motors_disabled = assume_motors_disabled

    def open(self, ip: str, *, config: AppConfig) -> DeviceSession:
        return AssumedVersionSession(
            self._inner.open(ip, config=config),
            module=self._module,
            current_version=self._current_version,
            assume_motors_disabled=self._assume_motors_disabled,
        )


def _module_config(config: AppConfig, module: UpgradeItemType) -> AppConfig:
    """在内存中只启用目标模块，并关闭 CO0 辅助（本脚本用假设版本）。"""
    return replace(
        config,
        common=replace(
            config.common,
            enabled_items=(module,),
            preflight_co0=False,
        ),
    )


def _installed(batch: BatchResult) -> bool:
    """只要目标模块进入 INSTALLED，就认为烧写阶段完成。"""
    return any(
        module.state is ModuleState.INSTALLED
        for device in batch.devices
        for module in device.modules
    )


def _print_report(batch: BatchResult, *, module: UpgradeItemType) -> None:
    print("=" * 72)
    print("临时恢复烧写（版本由操作员给定，复检使用同一组假设版本）")
    print("=" * 72)
    for device in batch.devices:
        print(f"{device.ip}: {device.state.value}")
        for result in device.modules:
            detail = f" ({result.verified_version.normalized})" if result.verified_version else ""
            print(f"  {result.item.value}: {result.state.value}{detail}")
            if result.error_code is not None:
                print(f"    error: {result.error_code.value}")
            if result.message:
                print(f"    message: {result.message}")
        if device.message:
            print(f"  device message: {device.message}")
    target = next(
        (
            module_result.item.value
            for device in batch.devices
            for module_result in device.modules
            if module_result.item is module
        ),
        module.value,
    )
    print("-" * 72)
    if _installed(batch):
        print(f"{target}: INSTALLED；复检使用假设版本，不能当作真实版本确认。")
    else:
        print(f"{target}: 未安装；请查看上面的 error/message。")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "临时恢复：用操作员给定的当前版本跳过 get_servo_version/"
            "get_tgpio_version，再调用生产烧写路径。"
        ),
    )
    parser.add_argument("--ip", required=True, help="控制器 IP")
    parser.add_argument(
        "--module",
        required=True,
        choices=("servo", "end_io"),
        help="要恢复的模块",
    )
    parser.add_argument(
        "--current-version",
        required=True,
        help="操作员确认的当前版本，例如 servo 5.0.18 / end_io 3.1.6",
    )
    parser.add_argument(
        "--assume-motors-disabled",
        action="store_true",
        help=(
            "仅 Servo 使用：当控制器 state=4 且使能状态不可读时，"
            "把全部关节当作断使能；其它状态仍按原门禁处理"
        ),
    )
    parser.add_argument(
        "--ack-recovery",
        action="store_true",
        help="确认已知版本由操作员给定，并接受跳过版本读取的风险",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只连接设备并按假设版本构建计划，不上传、不烧写、不重启",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出批次结果")
    return parser


def _run_dry_run(ip: str, config: AppConfig, factory: AssumedVersionFactory) -> int:
    """只构建假设版本计划，不写设备。"""
    session = factory.open(ip, config=config)
    try:
        plan = PreflightService().build_plan(
            session,
            BatchRequest(ips=(ip,), config=config),
        )
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.FAILURE)
    finally:
        # 关闭失败不掩盖计划结果
        with contextlib.suppress(Exception):
            session.close()

    print("=" * 72)
    print("dry-run：假设版本计划（未上传、未烧写、未重启）")
    print("=" * 72)
    for item in plan.items:
        current = "-" if item.current_version is None else item.current_version.normalized
        package = "-" if item.package is None else str(item.package.path)
        print(
            f"{item.item.value}: {item.state.value} {current} -> {item.target_version.normalized}"
        )
        print(f"  package: {package}")
    for warning in plan.warnings:
        print(f"warning: {warning}")
    return int(ExitCode.SUCCESS)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.dry_run and not args.ack_recovery:
        print("error: --ack-recovery is required for the temporary recovery path", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        module = UpgradeItemType(args.module)
        current_version = Version.parse(args.current_version)
    except (ValueError, VersionParseError) as exc:
        print(f"error: invalid module or version: {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)
    if not current_version.is_parseable:
        print(
            f"error: --current-version {args.current_version!r} is not parseable",
            file=sys.stderr,
        )
        return int(ExitCode.CONFIGURATION_ERROR)
    if not args.dry_run and module is UpgradeItemType.SERVO and not args.assume_motors_disabled:
        print(
            "error: Servo recovery requires --assume-motors-disabled; the flash tool "
            "otherwise refuses to flash when motor enable states are unreadable",
            file=sys.stderr,
        )
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        config = _load_config(module)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    config = _module_config(config, module)
    try:
        PreflightService().validate_local_resources(config)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)
    except Exception as exc:  # 诊断脚本：依赖或本地资源异常也要可读退出
        print(f"error: local resources: {exc}", file=sys.stderr)
        return int(ExitCode.FAILURE)

    with logging_run(config.common.log_dir):
        factory = AssumedVersionFactory(
            module=module,
            current_version=current_version,
            assume_motors_disabled=args.assume_motors_disabled,
        )

        if args.dry_run:
            return _run_dry_run(args.ip, config, factory)

        try:
            batch = build_xarm_upgrader((args.ip,), config, factory=factory).run()
        except UpgradeError as exc:
            print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
            return int(ExitCode.FAILURE)

        if args.json:
            print(
                {
                    "module": module.value,
                    "current_version": current_version.normalized,
                    "assume_motors_disabled": args.assume_motors_disabled,
                    "succeeded": batch.succeeded,
                    "installed": _installed(batch),
                    "devices": [
                        {
                            "ip": device.ip,
                            "state": device.state.value,
                            "message": device.message,
                            "modules": [
                                {
                                    "item": result.item.value,
                                    "state": result.state.value,
                                    "error_code": (
                                        None
                                        if result.error_code is None
                                        else result.error_code.value
                                    ),
                                    "message": result.message,
                                    "verified_version": (
                                        None
                                        if result.verified_version is None
                                        else result.verified_version.normalized
                                    ),
                                }
                                for result in device.modules
                            ],
                        }
                        for device in batch.devices
                    ],
                }
            )
        else:
            _print_report(batch, module=module)
        return int(ExitCode.SUCCESS if _installed(batch) else ExitCode.FAILURE)


if __name__ == "__main__":
    raise SystemExit(main())
