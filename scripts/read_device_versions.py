"""只读读取一台 xArm 控制器的身份与版本信息。

用途：实机核对 SDK 返回结构，确认 ``version_number``、逐轴
``get_servo_version``、``get_tgpio_version``、``get_power_board_version``
以及 SN/轴数/机型属性在目标设备上的真实取值。

安全边界：

* 只调用只读接口，不使能、不运动、不写参数；
* 不调用 ``clean_error()``，不隐式清除设备错误；
* 不改动驱动、不重启控制器；
* 每项独立捕获异常，单项失败不影响其余项读取。

用法::

    python scripts/read_device_versions.py --ip 192.168.1.76
    python scripts/read_device_versions.py --ip 192.168.1.76 --json

退出码：全部项读取并解析成功为 0，任一项失败为 1，参数或依赖错误为 2。
"""

from __future__ import annotations

import argparse
import contextlib
import json
from typing import Any

from xarm_upgrader.devices.sdk.adapter import XArmSdkAdapter
from xarm_upgrader.domain.exceptions import DeviceReadError

CONNECT_TIMEOUT_S = 10.0


def _build_api(ip: str) -> Any:
    """创建并连接 SDK 实例。

    显式使用 ``enable_report=True`` / ``report_type='rich'``，因为
    ``axis`` 与 ``device_type`` 只在富上报模式下可用。
    连接失败时以退出码 2 结束，不抛 traceback。
    """
    try:
        from xarm.wrapper import XArmAPI
    except ImportError as exc:
        raise SystemExit(f"error: xarm SDK 不可用: {exc}") from exc

    api = XArmAPI(
        port=ip,
        do_not_open=True,
        enable_report=True,
        report_type="rich",
    )
    try:
        api.connect(port=ip, timeout=CONNECT_TIMEOUT_S)
    except Exception as exc:
        # SDK 连接失败会抛通用异常，这里转成明确的退出码，不输出 traceback
        raise SystemExit(f"error: 无法连接到 {ip}: {exc}（只读，未执行任何写操作）") from exc
    if not getattr(api, "connected", False):
        raise SystemExit(f"error: 无法连接到 {ip}（只读，未执行任何写操作）")
    return api


def collect(api: Any) -> dict[str, Any]:
    """按固定顺序读取全部项，单项失败不影响其余项。"""
    adapter = XArmSdkAdapter(api)
    report: dict[str, Any] = {"items": [], "raw": {}}

    def add_item(
        name: str,
        raw: Any,
        parsed: Any,
        error: str | None,
        *,
        extra: dict[str, Any] | None = None,
    ) -> None:
        entry: dict[str, Any] = {
            "name": name,
            "raw": raw,
            "parsed": parsed,
            "error": error,
        }
        if extra:
            entry.update(extra)
        report["items"].append(entry)

    # 机型信息必须在任何 get_robot_sn() 调用之前抓取：
    # 该调用会把 sn / control_box_sn 属性从机型刷新成完整序列号。
    model_hint = getattr(api, "sn", None)
    control_model_hint = getattr(api, "control_box_sn", None)

    # 身份字段
    # 注意：xarm.sn / control_box_sn 属性在版本串解析路径下只有机型
    # （如 XI1305 / DG1000），完整 SN 必须经 get_robot_sn() 读取。
    for name, reader in (
        ("arm_sn", adapter.read_arm_sn),
        ("control_box_sn", adapter.read_control_box_sn),
        ("axis", adapter.read_axis_count),
        ("device_type", adapter.read_device_type),
    ):
        try:
            value = reader()
            add_item(name, value, value, None)
            report["raw"][name] = value
        except DeviceReadError as exc:
            add_item(name, None, None, str(exc))
            report["raw"][name] = None

    report["raw"]["sn_model_hint"] = model_hint
    report["raw"]["control_box_model_hint"] = control_model_hint
    add_item(
        "arm_model_hint",
        model_hint,
        model_hint,
        None,
        extra={"note": "来自版本串的机型，不是序列号"},
    )

    # 固件版本
    raw_firmware = getattr(api, "version_number", None)
    report["raw"]["version_number"] = (
        list(raw_firmware) if isinstance(raw_firmware, (tuple, list)) else raw_firmware
    )
    try:
        firmware = adapter.read_firmware_version()
        add_item("firmware", report["raw"]["version_number"], firmware.normalized, None)
    except DeviceReadError as exc:
        add_item("firmware", report["raw"]["version_number"], None, str(exc))

    # 关节驱动：逐轴读取，逐轴报错
    axis_value = report["raw"].get("axis")
    if isinstance(axis_value, int) and axis_value > 0:
        for axis in range(1, axis_value + 1):
            try:
                axis_version = adapter.read_servo_version(axis)
                add_item(
                    f"servo_{axis}",
                    axis_version.version.raw,
                    axis_version.version.normalized,
                    None,
                    extra={"axis": axis},
                )
            except DeviceReadError as exc:
                add_item(f"servo_{axis}", None, None, str(exc), extra={"axis": axis})
    else:
        add_item("servo", None, None, "轴数无效，未逐轴读取")

    # 末端驱动
    raw_tgpio = None
    try:
        raw_tgpio = api.get_tgpio_version()
        report["raw"]["tgpio_version"] = (
            list(raw_tgpio) if isinstance(raw_tgpio, (tuple, list)) else raw_tgpio
        )
        end_io = adapter.read_end_io_version()
        add_item("end_io", report["raw"]["tgpio_version"], end_io.normalized, None)
    except DeviceReadError as exc:
        add_item("end_io", report["raw"].get("tgpio_version"), None, str(exc))

    # 电源 / 安全
    # get_power_board_version 实际定义在 api.arm 上，由适配器负责解析调用目标
    try:
        raw_power = adapter.read_raw_power_board_version()
        report["raw"]["power_board_version"] = (
            list(raw_power) if isinstance(raw_power, (tuple, list)) else raw_power
        )
        power, safe = adapter.read_power_and_safe_versions()
        add_item("pwr", report["raw"]["power_board_version"], power.normalized, None)
        add_item("safe", report["raw"]["power_board_version"], safe.normalized, None)
    except DeviceReadError as exc:
        add_item("pwr", report["raw"].get("power_board_version"), None, str(exc))
        add_item("safe", report["raw"].get("power_board_version"), None, str(exc))

    return report


def _print_human(report: dict[str, Any]) -> None:
    print("=" * 64)
    print("设备身份与版本（只读）")
    print("=" * 64)
    for item in report["items"]:
        status = "OK  " if item["error"] is None else "FAIL"
        value = item["parsed"] if item["parsed"] is not None else "-"
        print(f"[{status}] {item['name']:<14} {value}")
        if item["error"]:
            print(f"        原因: {item['error']}")
    print("-" * 64)
    print("原始返回值:")
    print(json.dumps(report["raw"], ensure_ascii=False, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="只读读取 xArm 控制器的身份与版本信息，不执行任何写操作。",
    )
    parser.add_argument("--ip", required=True, help="控制器 IP，例如 192.168.1.76")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = parser.parse_args(argv)

    api = _build_api(args.ip)
    try:
        report = collect(api)
    finally:
        # 断开失败不应掩盖读取结果
        with contextlib.suppress(Exception):
            api.disconnect()

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        _print_human(report)

    failures = [item for item in report["items"] if item["error"]]
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
