"""只读探测 ``get_tgpio_version()`` 的实际返回结构。

用途：在实机上确认能否用 ``get_tgpio_version()`` 的返回值，按“前三段 = PWR、
后三段 = Safe”的方式读取电源板与安全板版本；同时读取
``get_power_board_version()`` 作为对照。

安全边界：

* 只调用只读版本接口，不使能、不运动、不写参数；
* 不调用 ``clean_error()``，不隐式清除设备错误；
* 不改动驱动、不上传、不重启控制器；
* 各项独立捕获异常，单项失败不影响其余项输出。

用法::

    python scripts/hardware_tgpio_version_probe.py --ip 192.168.1.76
    python scripts/hardware_tgpio_version_probe.py --ip 192.168.1.76 --json

退出码：读取成功且可拆分出六段为 0，读取失败或无法拆分六段为 1，
参数或依赖错误为 2。
"""

from __future__ import annotations

import argparse
import contextlib
import json
from typing import Any

CONNECT_TIMEOUT_S = 10.0


def _build_api(ip: str) -> Any:
    """创建并连接 SDK 实例；连接失败以退出码 2 结束。"""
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
        # SDK 连接失败会抛通用异常，这里转成明确退出码，不输出 traceback
        raise SystemExit(f"error: 无法连接到 {ip}: {exc}（只读，未执行任何写操作）") from exc
    if not getattr(api, "connected", False):
        raise SystemExit(f"error: 无法连接到 {ip}（只读，未执行任何写操作）")
    return api


def _jsonable(value: Any) -> Any:
    """把原始返回值转换为可 JSON 序列化的结构。"""
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    return value


def _split_segments(payload: Any) -> list[str] | None:
    """把版本返回值拆成段列表；无法识别时返回 ``None``。

    支持 ``"a.b.c"`` 形式的字符串，以及元素为整数/字符串的列表或元组。
    不做静默补段或截断，段数不足时由调用方报告。
    """
    if isinstance(payload, str):
        return payload.split(".")
    if isinstance(payload, (tuple, list)):
        return [str(item) for item in payload]
    return None


def _parse_version_result(result: Any) -> dict[str, Any]:
    """解析 ``(code, payload)`` 并输出前三段/后三段拆分结果。"""
    report: dict[str, Any] = {
        "raw": _jsonable(result),
        "code": None,
        "payload": None,
        "payload_type": None,
        "segments": None,
        "segment_count": None,
        "first_three": None,
        "last_three": None,
        "six_segment_split": False,
        "error": None,
    }
    if not isinstance(result, (tuple, list)) or len(result) < 2:
        report["error"] = f"unexpected structure: {result!r}"
        return report

    code, payload = result[0], result[1]
    report["code"] = code
    report["payload"] = _jsonable(payload)
    report["payload_type"] = type(payload).__name__

    segments = _split_segments(payload)
    if segments is None:
        report["error"] = f"unsupported payload type: {type(payload).__name__}"
        return report

    report["segments"] = segments
    report["segment_count"] = len(segments)
    report["first_three"] = ".".join(segments[:3]) if len(segments) >= 3 else None
    report["last_three"] = ".".join(segments[-3:]) if len(segments) >= 3 else None
    report["six_segment_split"] = len(segments) == 6

    if code != 0:
        report["error"] = f"code {code!r}"
    elif len(segments) != 6:
        report["error"] = (
            f"expected 6 segments to split PWR/Safe, got {len(segments)}: {payload!r}"
        )
    return report


def _call_power_board(api: Any) -> Any:
    """调用 ``get_power_board_version`` 作为对照；返回原始结果或异常文本。"""
    arm = getattr(api, "arm", None)
    for candidate in (arm, api):
        if candidate is None:
            continue
        reader = getattr(candidate, "get_power_board_version", None)
        if callable(reader):
            try:
                return reader()
            except Exception as exc:  # 诊断脚本汇总异常，不中断其它读取
                return {"error": f"{type(exc).__name__}: {exc}"}
    return {"error": "get_power_board_version is not available"}


def collect(api: Any) -> dict[str, Any]:
    """读取并解析 ``get_tgpio_version()``，附带 power board 对照值。"""
    try:
        raw_tgpio = api.get_tgpio_version()
    except Exception as exc:  # 诊断脚本汇总异常，不中断输出
        tgpio = _parse_version_result(None)
        tgpio["error"] = f"{type(exc).__name__}: {exc}"
    else:
        tgpio = _parse_version_result(raw_tgpio)

    power_raw = _call_power_board(api)
    return {
        "tgpio": tgpio,
        "power_board": {
            "raw": _jsonable(power_raw),
        },
    }


def _print_human(report: dict[str, Any]) -> None:
    tgpio = report["tgpio"]
    print("=" * 64)
    print("get_tgpio_version() 结构探测（只读）")
    print("=" * 64)
    print(f"原始返回值: {json.dumps(tgpio['raw'], ensure_ascii=False, default=str)}")
    print(f"code: {tgpio['code']!r}")
    print(f"payload 类型: {tgpio['payload_type']}")
    print(f"拆分结果: {tgpio['segments']}（共 {tgpio['segment_count']} 段）")
    print(f"前三段: {tgpio['first_three']}")
    print(f"后三段: {tgpio['last_three']}")
    print(f"是否正好六段: {tgpio['six_segment_split']}")
    if tgpio["error"]:
        print(f"错误: {tgpio['error']}")
    print("-" * 64)
    print(
        "get_power_board_version() 对照: "
        f"{json.dumps(report['power_board']['raw'], ensure_ascii=False, default=str)}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="只读验证 get_tgpio_version() 能否按前三段/后三段读取 PWR/Safe 版本。",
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

    return 0 if report["tgpio"]["error"] is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
