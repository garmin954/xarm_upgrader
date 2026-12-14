"""CO0 置高 + 使能复检探针（待真机验证）。

用途：验证操作员提出的硬件流程——先把控制器可配置输出 CO0 置高，再使能
机械臂，使 ``get_servo_version()`` 与 ``get_tgpio_version()`` 在重启后恢复
可读，从而让“重启后复检六类版本”能继续进行。

生产工具 ``xarm_new_product_tool`` **没有**该逻辑：全仓库没有
``set_cgpio_digital`` / ``CO0`` 调用，只有 ``command/api_test_cmd.py`` 的
``motion_enable(True)`` 测试命令，以及 ``handlers/fittings`` 的直接关节
使能寄存器命令。因此本探针属于新增硬件流程，必须先实机验证，不得直接接入
普升级主路径。

安全边界：

* 必须先跑 ``--preview-only`` 只读预览，确认 CO0 功能、CO0 当前值和电机
  状态；实际写操作必须同时显式传 ``--allow-enable-probe`` 与
  ``--ack-safe-pose``；
* 连接后先校验架构（``aarch64``）与身份（SN、控制器 SN、轴数、机型）；
* 写 CO0 前必须读到当前 CO0 值、输出功能为“通用输出”（0），且电机状态
  全部可读、全部断使能；任一未知即拒绝写入；
* 只做 CO0 置高、``motion_enable(True)``、``set_mode(0)``、``set_state(0)``；
  不调用任何运动、回零、清错或固件/Studio/驱动写接口；
* 无论成功、失败或超时，都尝试恢复：``motion_enable(False)`` 并把 CO0
  恢复到进入时的值；恢复失败会明确报告；
* 操作员必须确认机械臂处于安全姿态、急停已释放且触手可及、工作区内无人
  和障碍物；
* 必须显式传 ``--allow-enable-probe``，否则不连接设备。

用法::

    # 配置写在脚本顶部；下面只列运行模式
    python scripts/hardware_co0_enable_probe.py --ip 192.168.1.76 --preview-only
    python scripts/hardware_co0_enable_probe.py --ip 192.168.1.76 \
        --allow-enable-probe --ack-safe-pose --co0-only
    python scripts/hardware_co0_enable_probe.py --ip 192.168.1.76 \
        --allow-enable-probe --ack-safe-pose
    python scripts/hardware_co0_enable_probe.py --ip 192.168.1.76 \
        --allow-enable-probe --ack-safe-pose --json

退出码：``0`` 置高并使能后版本可读且恢复成功；``1`` 探针失败或恢复失败；
``2`` 参数、配置、依赖或授权错误。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from xarm_upgrader.application.ports import DeviceFactory as SessionFactory
from xarm_upgrader.config.loader import load_config_text
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.devices.sdk.adapter import XArmSdkAdapter
from xarm_upgrader.devices.xarm_controller.studio_ws import read_studio_version
from xarm_upgrader.domain.enums.device import Architecture
from xarm_upgrader.domain.exceptions import UpgradeError
from xarm_upgrader.exit_codes import ExitCode, exit_code_for_error
from xarm_upgrader.probes.report import identity_dict as _identity_dict

DEFAULT_IP = "192.168.1.76"
#: 本探针固定验证 CO0；不要改成其它输出，避免与操作员确认的流程不一致。
CO_INDEX = 0
#: SDK 的“通用输出”功能编号；其它编号说明 CO0 被配置成特殊功能，不能手写。
CO_FUNCTION_GENERAL_OUTPUT = 0
CONNECT_TIMEOUT_S = 10.0
#: 等待 CO0 回读为高/恢复的时限。
CO_WAIT_TIMEOUT_S = 5.0
#: 等待电机使能状态上报的时限。
MOTOR_STATE_TIMEOUT_S = 10.0
#: 等待电机使能状态上报的轮询间隔。
MOTOR_STATE_POLL_INTERVAL_S = 0.5
#: 等待使能后电机状态变为全使能的时限。
ENABLE_TIMEOUT_S = 10.0
#: 使能后等待 servo/end_io 版本变为可读的时限。
VERSION_TIMEOUT_S = 30.0
#: 轮询间隔。
POLL_INTERVAL_S = 0.5
#: Studio 版本读取超时；只记录，不参与探针成败。
STUDIO_TIMEOUT_S = 5.0

#: 脚本内置配置；修改目标版本、路径或超时时直接改这里。
INLINE_CONFIG = """
[common]
ip_file = ips.txt
items = firmware,studio,servo,end_io,safe,pwr
reboot_wait_s = 180
connect_timeout_s = 10
command_timeout_s = 60
retry = 1
flash_retry = 0
log_dir = log

[Paths]
package_root = packages
flash_tool_dir = tools

[Versions]
firmware_xarm = 2.8.2
studio_xarm = 2.8.2
servo_1305 = 5.0.19
end_io_1305 = 3.1.7
safe_mini = 5.6.15
pwr_mini = 5.6.11
"""

_SCRIPT_PATH = Path(__file__).resolve()
_PROJECT_ROOT = _SCRIPT_PATH.parents[1]


def _load_config() -> AppConfig:
    """加载脚本内置配置。"""
    return load_config_text(
        INLINE_CONFIG,
        source=_SCRIPT_PATH,
        project_root=_PROJECT_ROOT,
    )


REQUIRED_SDK_VERSIONS = ("firmware", "servo", "end_io", "safe", "pwr")


class ApiFactory(Protocol):
    """构造并连接底层 SDK 对象。"""

    def __call__(self, ip: str, timeout_s: float) -> Any: ...


class ProbeError(RuntimeError):
    """探针内部的明确失败；只用于诊断脚本，不进入生产异常体系。"""


def build_api(ip: str, timeout_s: float) -> Any:
    """创建并连接 xArm SDK。

    使用 ``check_is_ready=False``：本探针的目的就是在“未使能、可能 not ready”
    状态下连接；如果 SDK 要求 ready，探针根本无法执行。``rich`` 上报用于
    读取 ``motor_enable_states``。
    """
    try:
        from xarm.wrapper import XArmAPI
    except ImportError as exc:
        raise ModuleNotFoundError(f"xarm SDK is not available: {exc}") from exc

    api = XArmAPI(
        ip,
        do_not_open=True,
        enable_report=True,
        report_type="rich",
        check_is_ready=False,
    )
    api.connect(port=ip, timeout=timeout_s)
    if not getattr(api, "connected", False):
        raise ProbeError(f"xarm SDK did not report a connected session for {ip}")
    return api


def preflight(
    ip: str,
    config: AppConfig,
    *,
    session_factory: SessionFactory | None = None,
) -> dict[str, Any]:
    """用生产会话读取架构与身份；不写任何设备状态。

    先建立一次生产会话，读取架构和身份后关闭，再建立裸 SDK 连接用于本探针
    的写操作。两次连接是串行的，不会同时占用两个 SDK 客户端。
    """
    factory = session_factory or XArmControllerFactory()
    result: dict[str, Any] = {
        "ok": False,
        "architecture": None,
        "identity": None,
        "error": None,
        "close_error": None,
    }
    session = factory.open(ip, config=config)
    try:
        session.connect(config.common.connect_timeout_s)
        architecture = session.read_architecture()
        result["architecture"] = architecture.value
        identity = session.read_identity()
        result["identity"] = _identity_dict(identity)
        if architecture is not Architecture.AARCH64:
            result["error"] = f"unexpected architecture: {architecture.value}; expected aarch64"
        elif not identity.arm_sn or not identity.controller_sn:
            result["error"] = "identity is incomplete: arm or controller SN is empty"
        elif identity.axis_count <= 0:
            result["error"] = f"invalid axis count: {identity.axis_count}"
        else:
            result["ok"] = True
    except Exception as exc:  # 诊断脚本把 SSH/SDK 的任意异常转成报告
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        try:
            session.close()
        except Exception as exc:  # 关闭失败要报告，但不能掩盖前面的错误
            result["close_error"] = f"{type(exc).__name__}: {exc}"
            result["ok"] = False
    return result


def _capture(reader: Callable[[], Any]) -> dict[str, Any]:
    """执行一次读取，把成功或异常都转成统一结构。"""
    try:
        return {"ok": True, "value": reader(), "error": None}
    except Exception as exc:  # SDK 读取失败类型不稳定，统一记录
        return {"ok": False, "value": None, "error": f"{type(exc).__name__}: {exc}"}


def _read_cgpio_from_report(api: Any) -> dict[str, Any] | None:
    """从 rich 上报中读取 CO0 状态。

    真机在“未使能/not ready”状态下，``get_cgpio_state()`` 可能返回 code 1；
    但 rich 上报里的 ``cgpio_digital_output`` 位图仍会持续更新。优先用上报
    值，避免把“命令读不到”误判成“GPIO 模块故障”。
    """
    arm = getattr(api, "arm", None)
    report = getattr(arm, "report_data", None) if arm is not None else None
    if report is None:
        return None
    try:
        functional = int(report.cgpio_digital_output_function_io_status)
        configuring = int(report.cgpio_digital_output_configuration_io_status)
        functions = report.cgpio_digital_output_io_config
        module_state = int(report.cgpio_module_status)
        module_error = int(report.cgpio_module_error_code)
    except (AttributeError, TypeError, ValueError):
        return None
    if not isinstance(functions, (list, tuple)) or len(functions) <= CO_INDEX:
        return None
    return {
        "source": "report",
        "code": 0,
        "module_state": module_state,
        "module_error": module_error,
        "co0_functional": (functional >> CO_INDEX) & 1,
        "co0_configuring": (configuring >> CO_INDEX) & 1,
        "co0_function": int(functions[CO_INDEX]),
        "output_functions": [int(value) for value in functions],
    }


def read_cgpio_state(api: Any) -> dict[str, Any]:
    """读取控制器 GPIO 状态，返回 CO0 的输出值与输出功能。

    优先使用 rich 上报：``cgpio_digital_output`` 是输出位图，
    ``cgpio_digital_output_io_config`` 是每个输出的功能编号。上报不可用时
    回退到 ``get_cgpio_state()``：``states[4]`` 是数字输出功能状态，
    ``states[5]`` 是数字输出配置状态，``states[11]`` 是每个输出的功能编号。
    ``get_cgpio_digital()`` 读的是输入 CI/DI，不能用来回读 CO0。
    """
    report_state = _read_cgpio_from_report(api)
    if report_state is not None:
        return report_state

    code, states = api.get_cgpio_state()
    if code != 0:
        raise ProbeError(f"get_cgpio_state returned code {code}")
    if not isinstance(states, (list, tuple)) or len(states) < 12:
        raise ProbeError(f"get_cgpio_state returned an unexpected structure: {states!r}")
    output_functions = states[11]
    if not isinstance(output_functions, (list, tuple)) or len(output_functions) <= CO_INDEX:
        raise ProbeError(f"cgpio output function list is invalid: {output_functions!r}")
    return {
        "source": "get_cgpio_state",
        "code": code,
        "module_state": states[0],
        "module_error": states[1],
        "co0_functional": (states[4] >> CO_INDEX) & 1,
        "co0_configuring": (states[5] >> CO_INDEX) & 1,
        "co0_function": output_functions[CO_INDEX],
        "output_functions": list(output_functions),
    }


def read_versions_snapshot(
    adapter: XArmSdkAdapter,
    *,
    studio_reader: Callable[[], Any] | None,
) -> dict[str, Any]:
    """读取六类版本；每项独立捕获，单项失败不影响其它项。"""

    def servo_value() -> dict[str, str]:
        return {str(axis.axis): axis.version.normalized for axis in adapter.read_servo_versions()}

    def power_safe_value() -> dict[str, str]:
        power, safe = adapter.read_power_and_safe_versions()
        return {"pwr": power.normalized, "safe": safe.normalized}

    power_safe = _capture(power_safe_value)
    if power_safe["ok"]:
        safe_capture = {
            "ok": True,
            "value": power_safe["value"]["safe"],
            "error": None,
        }
        pwr_capture = {
            "ok": True,
            "value": power_safe["value"]["pwr"],
            "error": None,
        }
    else:
        safe_capture = {"ok": False, "value": None, "error": power_safe["error"]}
        pwr_capture = {"ok": False, "value": None, "error": power_safe["error"]}

    studio_capture: dict[str, Any]
    if studio_reader is None:
        studio_capture = {"ok": None, "value": None, "error": None, "skipped": True}
    else:
        studio_capture = _capture(lambda: studio_reader().normalized)

    return {
        "firmware": _capture(lambda: adapter.read_firmware_version().normalized),
        "studio": studio_capture,
        "servo": _capture(servo_value),
        "end_io": _capture(lambda: adapter.read_end_io_version().normalized),
        "safe": safe_capture,
        "pwr": pwr_capture,
    }


def read_robot_status(api: Any) -> dict[str, Any]:
    """读取控制器状态；只读属性，不需要使能。"""
    return {
        "connected": getattr(api, "connected", None),
        "state": getattr(api, "state", None),
        "mode": getattr(api, "mode", None),
        "error_code": getattr(api, "error_code", None),
        "warn_code": getattr(api, "warn_code", None),
    }


def observe(
    api: Any,
    adapter: XArmSdkAdapter,
    *,
    studio_reader: Callable[[], Any] | None,
) -> dict[str, Any]:
    """采集一次 CO0、控制器状态、电机状态与六类版本快照。"""
    return {
        "cgpio": _capture(lambda: read_cgpio_state(api)),
        "status": _capture(lambda: read_robot_status(api)),
        "motors": _capture(lambda: list(adapter.read_motor_enable_states())),
        "versions": read_versions_snapshot(adapter, studio_reader=studio_reader),
    }


def wait_until(
    predicate: Callable[[], bool],
    *,
    timeout_s: float,
    interval_s: float = POLL_INTERVAL_S,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[bool, float, str | None]:
    """轮询直到条件成立或超时；返回 ``(ok, elapsed, last_error)``。"""
    started = clock()
    last_error: str | None = None
    while True:
        try:
            if predicate():
                return True, clock() - started, None
            last_error = None
        except Exception as exc:  # 上报尚未到达时 adapter 会抛读取错误
            last_error = f"{type(exc).__name__}: {exc}"
        elapsed = clock() - started
        if elapsed >= timeout_s:
            return False, elapsed, last_error
        sleep(interval_s)


def _action(name: str, reader: Callable[[], Any]) -> dict[str, Any]:
    """执行一次写操作，记录返回值或异常。"""
    try:
        code = reader()
        return {"name": name, "code": code, "ok": code == 0, "error": None}
    except Exception as exc:
        return {
            "name": name,
            "code": None,
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
        }


def _motor_states_known(adapter: XArmSdkAdapter, axis_count: int) -> bool:
    return len(adapter.read_motor_enable_states()) >= axis_count


def _all_enabled(adapter: XArmSdkAdapter) -> bool:
    return all(adapter.read_motor_enable_states())


def _all_disabled(adapter: XArmSdkAdapter) -> bool:
    return all(not state for state in adapter.read_motor_enable_states())


def _versions_readable(
    adapter: XArmSdkAdapter,
    *,
    studio_reader: Callable[[], Any] | None,
    require_studio: bool,
) -> bool:
    """检查必要版本是否全部可读；Studio 默认只记录，不参与门禁。"""
    snapshot = read_versions_snapshot(adapter, studio_reader=studio_reader)
    names = REQUIRED_SDK_VERSIONS + (("studio",) if require_studio else ())
    return all(bool(snapshot[name]["ok"]) for name in names)


def _servo_versions_readable(adapter: XArmSdkAdapter) -> bool:
    """只检查 servo 版本；CO0-only 先确认用户关心的关节版本。"""
    adapter.read_servo_versions()
    return True


def _end_io_version_readable(adapter: XArmSdkAdapter) -> bool:
    """只检查 end_io 版本；用于确认 CO0-only 是否也能恢复末端板读取。"""
    adapter.read_end_io_version()
    return True


def _restore(
    api: Any,
    adapter: XArmSdkAdapter,
    *,
    original_co0: int,
    writes_attempted: list[str],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    studio_reader: Callable[[], Any] | None,
) -> dict[str, Any]:
    """把电机断使能，并把 CO0 恢复到进入探针时的值。

    先断使能、再降 CO0；与操作员手动流程的逆序一致。任何一步失败都继续
    尝试下一步，最终结果一并报告。
    """
    if not writes_attempted:
        return {
            "attempted": False,
            "ok": True,
            "actions": [],
            "motor_disabled": True,
            "co0_restored": True,
            "observed": None,
        }

    actions: list[dict[str, Any]] = []
    if "motion_enable(True)" in writes_attempted:
        # 不管当前是否已经断使能，都再下发一次断使能：命令可能延迟生效，
        # 恢复必须覆盖这个时间窗。
        disable_action = _action("motion_enable(False)", lambda: api.motion_enable(False))
        motor_disabled, _, _ = wait_until(
            lambda: _all_disabled(adapter),
            timeout_s=CO_WAIT_TIMEOUT_S,
            clock=clock,
            sleep=sleep,
        )
        disable_action["readback_ok"] = motor_disabled
        disable_action["ok"] = motor_disabled
        actions.append(disable_action)
    else:
        motor_disabled = True

    if "set_cgpio_digital(high)" in writes_attempted:
        # 同上：即使此刻回读仍是原值，也写回原值，防止延迟生效留下高电平。
        cgpio_action = _action(
            "set_cgpio_digital(restore)",
            lambda: api.set_cgpio_digital(CO_INDEX, original_co0, sync=False),
        )
        co0_restored, _, _ = wait_until(
            lambda: read_cgpio_state(api)["co0_configuring"] == original_co0,
            timeout_s=CO_WAIT_TIMEOUT_S,
            clock=clock,
            sleep=sleep,
        )
        cgpio_action["readback_ok"] = co0_restored
        cgpio_action["ok"] = co0_restored
        actions.append(cgpio_action)
    else:
        co0_restored = True

    return {
        "attempted": True,
        "ok": motor_disabled and co0_restored,
        "actions": actions,
        "motor_disabled": motor_disabled,
        "co0_restored": co0_restored,
        "original_co0": original_co0,
        "observed": observe(api, adapter, studio_reader=studio_reader),
    }


def _checks(
    *,
    preflight_result: dict[str, Any],
    before: dict[str, Any],
    after: dict[str, Any],
    already_enabled: bool,
    co0_only: bool,
    co0_high_confirmed: bool,
    writes_attempted: list[str],
    restore: dict[str, Any],
    axis_count: int,
) -> dict[str, Any]:
    """汇总探针判据；``succeeded`` 是全部必需项的与。"""
    cg = before["cgpio"]
    cg_value = cg["value"] if cg["ok"] else {}
    status_value = before["status"]["value"] if before["status"]["ok"] else {}
    motor_before = before["motors"]
    after_versions = after["versions"]

    cgpio_ok = (
        bool(cg["ok"]) and cg_value.get("module_state") == 0 and cg_value.get("module_error") == 0
    )
    motor_known = bool(motor_before["ok"]) and len(motor_before["value"] or []) >= axis_count
    motor_after_ok = bool(after["motors"]["ok"]) and all(after["motors"]["value"] or [])
    ledger = {
        "preflight_ok": bool(preflight_result["ok"]),
        "status_known": bool(before["status"]["ok"]),
        "controller_error_free": status_value.get("error_code") in (0, None),
        "co0_readable": cgpio_ok,
        "co0_general_output": already_enabled or (cgpio_ok and cg_value.get("co0_function") == 0),
        "motor_states_known": motor_known,
        "co0_high_confirmed": already_enabled or co0_high_confirmed,
        "arm_enabled": already_enabled or co0_only or motor_after_ok,
        "servo_versions_readable": bool(after_versions.get("servo", {}).get("ok")),
        "end_io_version_readable": bool(after_versions.get("end_io", {}).get("ok")),
        "sdk_versions_readable": all(
            bool(after_versions.get(name, {}).get("ok")) for name in REQUIRED_SDK_VERSIONS
        ),
        "restored": (not writes_attempted) or bool(restore["ok"]),
    }
    if co0_only:
        # CO0-only 的目标是验证“不使能也能读版本”，错误码只记录，
        # 不作为失败条件；完整使能路径仍然要求 error_code=0。
        required = {name: ok for name, ok in ledger.items() if name != "controller_error_free"}
        ledger["succeeded"] = all(required.values())
    else:
        ledger["succeeded"] = all(ledger.values())
    return ledger


def _execute_enable(
    api: Any,
    adapter: XArmSdkAdapter,
    report: dict[str, Any],
    *,
    writes: list[str],
    enable_timeout_s: float,
    version_timeout_s: float,
    co0_only: bool,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    studio_reader: Callable[[], Any] | None,
) -> None:
    """按固定顺序执行 CO0 置高与使能；失败即停止并返回。

    ``writes`` 由调用方持有并原地追加，保证即使这里抛异常，外层 ``finally``
    也知道已经尝试过哪些写操作。
    """
    writes.append("set_cgpio_digital(high)")
    high_action = _action(
        "set_cgpio_digital(high)",
        lambda: api.set_cgpio_digital(CO_INDEX, 1, sync=False),
    )
    # 真机实测：state=4 时该命令可能返回 code 1，但输出仍会生效且上报
    # 有延迟。因此是否成功以回读为准，不能只看返回码。
    co0_high_confirmed, _, _ = wait_until(
        lambda: read_cgpio_state(api)["co0_configuring"] == 1,
        timeout_s=CO_WAIT_TIMEOUT_S,
        clock=clock,
        sleep=sleep,
    )
    high_action["readback_ok"] = co0_high_confirmed
    high_action["ok"] = co0_high_confirmed
    report["actions"].append(high_action)
    report["co0_high_confirmed"] = co0_high_confirmed
    if not co0_high_confirmed:
        report["notes"].append("CO0 did not read back high within the timeout")
        return

    if co0_only:
        servo_readable, servo_wait_s, _ = wait_until(
            lambda: _servo_versions_readable(adapter),
            timeout_s=version_timeout_s,
            clock=clock,
            sleep=sleep,
        )
        end_io_readable, end_io_wait_s, _ = wait_until(
            lambda: _end_io_version_readable(adapter),
            timeout_s=version_timeout_s,
            clock=clock,
            sleep=sleep,
        )
        report["co0_wait_s"] = {
            "servo": round(servo_wait_s, 3),
            "end_io": round(end_io_wait_s, 3),
        }
        report["after_enable"] = observe(api, adapter, studio_reader=studio_reader)
        report["notes"].append(
            "CO0-only mode: motion_enable was not called; servo versions "
            + ("readable" if servo_readable else "did not become readable within the timeout")
            + "; end_io version "
            + ("readable" if end_io_readable else "did not become readable within the timeout")
        )
        return

    writes.append("motion_enable(True)")
    enable_action = _action("motion_enable(True)", lambda: api.motion_enable(True))
    enabled_ok, _, _ = wait_until(
        lambda: _all_enabled(adapter),
        timeout_s=enable_timeout_s,
        clock=clock,
        sleep=sleep,
    )
    enable_action["readback_ok"] = enabled_ok
    enable_action["ok"] = enabled_ok
    report["actions"].append(enable_action)
    if not enabled_ok:
        report["notes"].append("motor enable states did not become all enabled within the timeout")
        report["after_enable"] = observe(api, adapter, studio_reader=studio_reader)
        return

    writes.append("set_mode(0)")
    mode_action = _action("set_mode(0)", lambda: api.set_mode(0))
    mode_ok, _, _ = wait_until(
        lambda: getattr(api, "mode", None) == 0,
        timeout_s=CO_WAIT_TIMEOUT_S,
        clock=clock,
        sleep=sleep,
    )
    mode_action["readback_ok"] = mode_ok
    mode_action["ok"] = mode_ok
    report["actions"].append(mode_action)
    if not mode_ok:
        report["after_enable"] = observe(api, adapter, studio_reader=studio_reader)
        return

    writes.append("set_state(0)")
    state_action = _action("set_state(0)", lambda: api.set_state(0))
    state_ok, _, _ = wait_until(
        lambda: getattr(api, "state", None) == 0,
        timeout_s=CO_WAIT_TIMEOUT_S,
        clock=clock,
        sleep=sleep,
    )
    state_action["readback_ok"] = state_ok
    state_action["ok"] = state_ok
    report["actions"].append(state_action)
    if not state_ok:
        report["after_enable"] = observe(api, adapter, studio_reader=studio_reader)
        return

    readable, _, _ = wait_until(
        lambda: _versions_readable(adapter, studio_reader=None, require_studio=False),
        timeout_s=version_timeout_s,
        clock=clock,
        sleep=sleep,
    )
    report["after_enable"] = observe(api, adapter, studio_reader=studio_reader)
    if not readable:
        report["notes"].append("SDK versions did not become readable within the timeout")


def probe(
    ip: str,
    config: AppConfig,
    *,
    session_factory: SessionFactory | None = None,
    api: Any | None = None,
    api_factory: ApiFactory | None = None,
    studio_reader: Callable[[], Any] | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    enable_timeout_s: float = ENABLE_TIMEOUT_S,
    version_timeout_s: float = VERSION_TIMEOUT_S,
    preview_only: bool = False,
    co0_only: bool = False,
) -> dict[str, Any]:
    """执行一次 CO0 置高 + 使能 + 读版本 + 恢复探针。

    ``api`` 可注入假对象用于离线测试；为 ``None`` 时用 ``api_factory`` 或
    ``build_api`` 建立真实连接。``preview_only=True`` 只读预览：读取 CO0、
    电机状态和版本基线，通过门禁即返回，不写任何设备状态。
    ``co0_only=True`` 只置高 CO0 并等待版本可读，不调用 ``motion_enable``；
    用于验证“仅 CO0 是否足够复检”这一更安全的路径。
    """
    report: dict[str, Any] = {
        "ip": ip,
        "preflight": None,
        "already_enabled": False,
        "before": None,
        "actions": [],
        "co0_high_confirmed": False,
        "after_enable": None,
        "restore": {"attempted": False, "ok": True, "actions": []},
        "checks": {},
        "writes_attempted": [],
        "preview_only": preview_only,
        "co0_only": co0_only,
        "notes": [
            "CO0 high + enable is a new hardware procedure; production tool has no such logic",
            "only CO0/motion_enable/set_mode/set_state are written; no motion command is sent",
        ],
    }

    preflight_result = preflight(ip, config, session_factory=session_factory)
    report["preflight"] = preflight_result
    if not preflight_result["ok"]:
        report["checks"] = {"preflight_ok": False, "succeeded": False}
        return report

    identity = preflight_result["identity"]
    axis_count = int(identity["axis_count"])
    if identity["arm_model"] not in {"XF1305", "XI1305", "XS1305"}:
        report["notes"].append(
            f"arm model is {identity['arm_model']}; official production support is "
            "XF1305/XI1305/XS1305"
        )
    created_api = api is None
    api_object = api if api is not None else (api_factory or build_api)(ip, CONNECT_TIMEOUT_S)
    adapter = XArmSdkAdapter(api_object)

    try:
        before = observe(api_object, adapter, studio_reader=studio_reader)
        if not before["motors"]["ok"]:
            # rich 上报刚到连接建立时可能还是 -1；等它到达，不能把未知
            # 当成断使能。
            wait_until(
                lambda: _motor_states_known(adapter, axis_count),
                timeout_s=MOTOR_STATE_TIMEOUT_S,
                interval_s=MOTOR_STATE_POLL_INTERVAL_S,
                clock=clock,
                sleep=sleep,
            )
            before["motors"] = _capture(lambda: list(adapter.read_motor_enable_states()))
        report["before"] = before

        cg = before["cgpio"]
        cg_value = cg["value"] if cg["ok"] else {}
        status = before["status"]
        status_value = status["value"] if status["ok"] else {}
        motor_before = before["motors"]
        motor_values = list(motor_before["value"] or []) if motor_before["ok"] else []
        cgpio_ok = (
            bool(cg["ok"])
            and cg_value.get("module_state") == 0
            and cg_value.get("module_error") == 0
        )
        motor_known = bool(motor_before["ok"]) and len(motor_values) >= axis_count

        if not status["ok"]:
            report["notes"].append("controller status is unreadable; refusing to write")
            return _finish(report, axis_count, writes_attempted=[])
        error_code = status_value.get("error_code")
        if error_code not in (0, None):
            if co0_only:
                # CO0-only 不调用 motion_enable，不涉及运动；操作员已确认
                # 该路径可在急停/错误状态下读取 servo 版本。仍记录错误码，
                # 但不因此阻断 CO0 写入。
                report["notes"].append(
                    f"controller error_code={error_code!r}; CO0-only continues "
                    "because motion_enable is not called"
                )
            else:
                report["notes"].append(
                    f"controller error_code={error_code!r}; refusing to write CO0 or enable. "
                    "Release the emergency stop, confirm the controller is error-free, then retry"
                )
                return _finish(report, axis_count, writes_attempted=[])
        if status_value.get("state") != 0:
            report["notes"].append(
                "controller reports state={!r}; confirm the emergency stop is released "
                "and the arm is in a safe pose".format(status_value.get("state"))
            )
        if not cgpio_ok:
            report["notes"].append(
                "CO0 state is unreadable or the controller GPIO module is not normal"
            )
            return _finish(report, axis_count, writes_attempted=[])
        if not motor_known:
            report["notes"].append("motor enable states are unknown; refusing to write")
            return _finish(report, axis_count, writes_attempted=[])
        if all(motor_values[:axis_count]):
            report["already_enabled"] = True
            report["notes"].append("the arm is already enabled; skipping CO0 and enable writes")
            after = observe(api_object, adapter, studio_reader=studio_reader)
            report["after_enable"] = after
            return _finish(report, axis_count, writes_attempted=[])
        if any(motor_values[:axis_count]):
            report["notes"].append("motor enable states are mixed; refusing to write")
            return _finish(report, axis_count, writes_attempted=[])
        if cg_value.get("co0_function") != CO_FUNCTION_GENERAL_OUTPUT:
            report["notes"].append(
                "CO0 is not configured as a general output; "
                f"function={cg_value.get('co0_function')!r}, expected 0"
            )
            return _finish(report, axis_count, writes_attempted=[])

        if preview_only:
            report["notes"].append("preview only; no CO0 or enable write was performed")
            report["checks"] = {
                "preflight_ok": True,
                "co0_readable": True,
                "co0_general_output": True,
                "motor_states_known": True,
                "succeeded": True,
            }
            return report

        writes: list[str] = []
        try:
            _execute_enable(
                api_object,
                adapter,
                report,
                writes=writes,
                enable_timeout_s=enable_timeout_s,
                version_timeout_s=version_timeout_s,
                co0_only=co0_only,
                clock=clock,
                sleep=sleep,
                studio_reader=studio_reader,
            )
        finally:
            original_co0 = int(cg_value.get("co0_configuring", 0))
            report["restore"] = _restore(
                api_object,
                adapter,
                original_co0=original_co0,
                writes_attempted=writes,
                clock=clock,
                sleep=sleep,
                studio_reader=studio_reader,
            )
        return _finish(report, axis_count, writes_attempted=writes)
    finally:
        if created_api:
            with contextlib.suppress(Exception):  # 关闭失败不覆盖探针结果
                api_object.disconnect()


def _finish(
    report: dict[str, Any],
    axis_count: int,
    *,
    writes_attempted: list[str],
) -> dict[str, Any]:
    """补齐报告中的判据。"""
    report["writes_attempted"] = list(writes_attempted)
    before = report["before"] or {
        "cgpio": {"ok": False, "value": None, "error": None},
        "status": {"ok": False, "value": None, "error": None},
        "motors": {"ok": False, "value": None, "error": None},
        "versions": {},
    }
    after = report["after_enable"] or before
    report["checks"] = _checks(
        preflight_result=report["preflight"] or {"ok": False},
        before=before,
        after=after,
        already_enabled=bool(report["already_enabled"]),
        co0_only=bool(report.get("co0_only")),
        co0_high_confirmed=bool(report["co0_high_confirmed"]),
        writes_attempted=writes_attempted,
        restore=report["restore"],
        axis_count=axis_count,
    )
    return report


def exit_code(report: dict[str, Any]) -> int:
    """按判据返回退出码。"""
    return int(ExitCode.SUCCESS) if report["checks"]["succeeded"] else int(ExitCode.FAILURE)


def _print_human(report: dict[str, Any]) -> None:
    """打印操作员可读的探针结果。"""
    print("=" * 72)
    print(f"CO0 置高 + 使能复检探针：{report['ip']}")
    if report.get("preview_only"):
        print("模式：只读预览（不写 CO0、不使能）")
    elif report.get("co0_only"):
        print("模式：只置 CO0，不调用 motion_enable")
    print("=" * 72)
    pre = report["preflight"]
    print(f"前置校验: ok={pre['ok']} architecture={pre['architecture']}")
    if pre.get("identity"):
        identity = pre["identity"]
        print(
            "  arm_sn={arm_sn} controller_sn={controller_sn} axis={axis_count}".format(**identity)
        )
    if pre.get("error"):
        print(f"  错误: {pre['error']}")
    if report["before"]:
        before = report["before"]
        print("-" * 72)
        print("使能前:")
        print(f"  状态: {json.dumps(before['status'], ensure_ascii=False)}")
        print(f"  CO0: {json.dumps(before['cgpio'], ensure_ascii=False)}")
        print(f"  电机: {json.dumps(before['motors'], ensure_ascii=False)}")
        print(f"  servo: {json.dumps(before['versions'].get('servo'), ensure_ascii=False)}")
        print(f"  end_io: {json.dumps(before['versions'].get('end_io'), ensure_ascii=False)}")
    if report["actions"]:
        print("-" * 72)
        print("写入动作:")
        for action in report["actions"]:
            print(f"  {action['name']}: {json.dumps(action, ensure_ascii=False)}")
    if report["after_enable"]:
        after = report["after_enable"]
        print("-" * 72)
        print("使能后:")
        print(f"  状态: {json.dumps(after['status'], ensure_ascii=False)}")
        print(f"  电机: {json.dumps(after['motors'], ensure_ascii=False)}")
        for name in ("firmware", "studio", "servo", "end_io", "safe", "pwr"):
            print(f"  {name}: {json.dumps(after['versions'].get(name), ensure_ascii=False)}")
    print("-" * 72)
    print(f"恢复: {json.dumps(report['restore'], ensure_ascii=False)}")
    print("-" * 72)
    for name, ok in report["checks"].items():
        if name == "succeeded":
            continue
        print(f"[{'OK  ' if ok else 'FAIL'}] {name}")
    print(f"结果: {'PASS' if report['checks']['succeeded'] else 'FAIL'}")
    print("未发送任何运动、回零或清错命令。")
    if not report.get("preview_only"):
        print("探针结束后应已断使能并恢复 CO0；请以“恢复”一节的实际回读为准。")


def main(argv: list[str] | None = None) -> int:
    """CLI 入口。"""
    parser = argparse.ArgumentParser(
        description="CO0 置高 + 使能复检探针；会写 CO0 并短暂使能机械臂。",
    )
    parser.add_argument("--ip", default=DEFAULT_IP, help=f"目标 IP（默认 {DEFAULT_IP}）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    parser.add_argument(
        "--preview-only",
        action="store_true",
        help="只读预览 CO0/电机/版本基线，不写 CO0、不使能",
    )
    parser.add_argument(
        "--co0-only",
        action="store_true",
        help="只置高 CO0 并等待版本可读，不调用 motion_enable",
    )
    parser.add_argument(
        "--enable-timeout-s",
        type=float,
        default=ENABLE_TIMEOUT_S,
        help=f"等待电机使能状态的时限（默认 {ENABLE_TIMEOUT_S}s）",
    )
    parser.add_argument(
        "--version-timeout-s",
        type=float,
        default=VERSION_TIMEOUT_S,
        help=f"等待版本可读的时限（默认 {VERSION_TIMEOUT_S}s）",
    )
    parser.add_argument(
        "--allow-enable-probe",
        action="store_true",
        help="确认允许写 CO0 并短暂使能机械臂；缺少时拒绝执行",
    )
    parser.add_argument(
        "--ack-safe-pose",
        action="store_true",
        help="确认机械臂处于安全姿态、急停已释放且触手可及、工作区无人",
    )
    args = parser.parse_args(argv)

    if args.preview_only and args.co0_only:
        print("error: --preview-only and --co0-only are mutually exclusive", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)
    if not args.preview_only:
        if not args.allow_enable_probe:
            print(
                "error: refusing to run the CO0 enable probe without --allow-enable-probe",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)
        if not args.ack_safe_pose:
            print(
                "error: refusing to enable the arm without --ack-safe-pose",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)
    if args.enable_timeout_s <= 0 or args.version_timeout_s <= 0:
        print("error: timeouts must be positive", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        config = _load_config()
    except (UpgradeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    def studio_reader() -> Any:
        return read_studio_version(args.ip, timeout_s=STUDIO_TIMEOUT_S)

    try:
        report = probe(
            args.ip,
            config,
            studio_reader=studio_reader,
            enable_timeout_s=args.enable_timeout_s,
            version_timeout_s=args.version_timeout_s,
            preview_only=args.preview_only,
            co0_only=args.co0_only,
        )
    except ModuleNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(exit_code_for_error(exc))
    except Exception as exc:  # SDK 连接/断开等异常类型不稳定，统一转退出码
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return int(ExitCode.FAILURE)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        _print_human(report)
    return exit_code(report)


if __name__ == "__main__":
    raise SystemExit(main())
