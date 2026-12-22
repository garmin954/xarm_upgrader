"""xArm SDK 只读适配器：把 ``XArmAPI`` 的原始返回值转换为领域模型。

只做读取，不调用任何写接口，也不隐式 ``clean_error()``。固件版本取
``xarm.version_number``，关节驱动逐轴读 ``get_servo_version``，末端读
``get_tgpio_version``，电源/安全读 ``get_power_board_version``（前三位
电源、后三位安全）。返回值必须 ``code == 0`` 且可解析，否则抛
``DeviceReadError``。
"""

from __future__ import annotations

from typing import Any, Protocol

from xarm_upgrader.domain.exceptions import DeviceReadError
from xarm_upgrader.domain.models.device import AxisVersion, ControllerStatus, DeviceVersions
from xarm_upgrader.domain.models.version import Version

_POWER_BOARD_FIELDS = 6
_ABSENT_VERSION = "*.*.*"
_READ_ERROR_HINT = (
    "check the controller error state (error_code/warn_code), resolve any "
    "controller error, then retry"
)


class SdkLike(Protocol):
    """适配器依赖的 SDK 只读接口子集；真实实现是 ``xarm.XArmAPI``。"""

    @property
    def version_number(self) -> Any: ...

    @property
    def sn(self) -> Any: ...

    @property
    def control_box_sn(self) -> Any: ...

    @property
    def axis(self) -> Any: ...

    @property
    def device_type(self) -> Any: ...

    @property
    def motor_enable_states(self) -> Any: ...

    def get_servo_version(self, servo_id: int) -> Any: ...

    def get_tgpio_version(self) -> Any: ...

    def get_robot_sn(self) -> Any: ...

    def get_power_board_version(self) -> Any: ...


def _version_from_triple(value: Any, *, what: str) -> Version:
    """把 ``(major, minor, revision)`` 元组转换成 ``Version``。"""
    if not isinstance(value, (tuple, list)) or len(value) != 3:
        raise DeviceReadError(
            f"{what} is not a 3-element version tuple: {value!r}",
            stage="sdk",
        )
    parts: list[int] = []
    for part in value:
        if isinstance(part, bool) or not isinstance(part, int):
            raise DeviceReadError(
                f"{what} contains a non-integer part: {value!r}",
                stage="sdk",
            )
        parts.append(part)
    return Version.parse(".".join(str(part) for part in parts))


def _with_hint(message: str, hint: str | None) -> str:
    """把可选的操作提示追加到错误消息。"""
    return message if hint is None else f"{message}; {hint}"


def _version_from_string(value: Any, *, what: str, hint: str | None = None) -> Version:
    """把 SDK 返回的版本字符串转换成 ``Version``；不可解析即报错。"""
    if not isinstance(value, str):
        raise DeviceReadError(
            _with_hint(f"{what} is not a string: {value!r}", hint),
            stage="sdk",
        )
    version = Version.try_parse(value)
    if not version.is_parseable:
        raise DeviceReadError(
            _with_hint(f"{what} is not a parseable version: {value!r}", hint),
            stage="sdk",
        )
    return version


def _require_code(result: Any, *, what: str, hint: str | None = None) -> Any:
    """校验 ``(code, payload)`` 的 code 为 0，并返回 payload。"""
    if not isinstance(result, (tuple, list)) or len(result) < 2:
        raise DeviceReadError(
            _with_hint(f"{what} returned an unexpected structure: {result!r}", hint),
            stage="sdk",
        )
    code = result[0]
    if code != 0:
        raise DeviceReadError(
            _with_hint(f"{what} failed with code {code!r}", hint),
            stage="sdk",
        )
    return result[1]


def _require_int(value: Any, *, what: str) -> int:
    """校验正整数属性。"""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DeviceReadError(
            f"{what} is not a positive integer: {value!r}",
            stage="sdk",
        )
    return value


class XArmSdkAdapter:
    """封装一台设备上的 SDK 只读调用。"""

    def __init__(self, sdk: SdkLike) -> None:
        """绑定一台已经连接并初始化的 SDK 对象。

        适配器只保存引用并转发只读调用，不负责连接、断开、重连或清理
        错误状态。
        """
        # 只持有 SDK 引用，不接管其连接生命周期；所有读取方法都通过该引用转发。
        self._sdk = sdk

    def read_firmware_version(self) -> Version:
        """读取控制器固件版本。"""
        return _version_from_triple(self._sdk.version_number, what="version_number")

    def read_arm_sn(self) -> str:
        """读取机械臂完整序列号。

        注意：``xarm.sn`` 属性返回的是**机型**（如 ``XI1305``），不是序列号。
        完整序列号必须调用 ``get_robot_sn()``，该调用同时刷新机械臂与控制盒
        的 SN。
        """
        return self._read_sn_via(get_robot_sn=True, what="get_robot_sn")

    def read_control_box_sn(self) -> str:
        """读取控制盒完整序列号。

        同样必须经 ``get_robot_sn()`` 读取；``control_box_sn`` 属性只有机型。
        """
        return self._read_sn_via(get_robot_sn=False, what="control_box_sn")

    def _read_sn_via(self, *, get_robot_sn: bool, what: str) -> str:
        """通过 ``get_robot_sn()`` 刷新并读取 SN。

        该调用同时填充机械臂与控制盒 SN，因此读取任意一个都会先刷新两者。
        """
        getter = getattr(self._sdk, "get_robot_sn", None)
        if not callable(getter):
            raise DeviceReadError(
                "get_robot_sn is not available on the SDK object",
                stage="sdk",
            )
        _require_code(getter(), what="get_robot_sn")
        value = getattr(self._sdk, "sn" if get_robot_sn else "control_box_sn", None)
        return self._require_sn(value, what=what)

    def read_axis_count(self) -> int:
        """读取实际轴数；运行时以该值为准，不按 SN 推断。"""
        return _require_int(self._sdk.axis, what="axis")

    def read_motor_enable_states(self) -> tuple[bool, ...]:
        """读取轴 1..N 的电机使能状态；``True`` 表示使能。

        SDK 的 ``motor_enable_states`` 来自 rich 状态上报，取值
        ``0``=断使能、``1``=使能；``-1`` 表示上报尚未到达，不能猜成
        断使能。驱动烧写前必须全为 ``False``，否则拒绝烧写。
        """
        axis_count = self.read_axis_count()
        values = getattr(self._sdk, "motor_enable_states", None)
        if not isinstance(values, (list, tuple)) or len(values) < axis_count:
            raise DeviceReadError(
                f"motor_enable_states is not a {axis_count}-element sequence: {values!r}",
                stage="sdk",
            )
        states: list[bool] = []
        for axis in range(1, axis_count + 1):
            value = values[axis - 1]
            if isinstance(value, bool):
                states.append(value)
            elif isinstance(value, int) and value in (0, 1):
                states.append(bool(value))
            else:
                raise DeviceReadError(
                    f"motor_enable_states[{axis}] is {value!r}; expected 0 or 1 "
                    "(the rich status report must have arrived)",
                    stage="sdk",
                )
        return tuple(states)

    def read_device_type(self) -> int:
        """读取机型编号，用于固件包内二进制名。"""
        return _require_int(self._sdk.device_type, what="device_type")

    def read_controller_status(self) -> ControllerStatus:
        """读取控制器状态与错误码；缺失或非整数即视为不可读。"""
        values: dict[str, int] = {}
        for name in ("state", "mode", "error_code", "warn_code"):
            value = getattr(self._sdk, name, None)
            if isinstance(value, bool) or not isinstance(value, int):
                raise DeviceReadError(
                    f"{name} is not an integer: {value!r}",
                    stage="sdk",
                )
            values[name] = value
        return ControllerStatus(
            state=values["state"],
            mode=values["mode"],
            error_code=values["error_code"],
            warn_code=values["warn_code"],
        )

    def read_servo_version(self, axis: int) -> AxisVersion:
        """读取单个关节轴的驱动版本。

        供诊断脚本逐轴报错使用；正式升级流程仍走 ``read_servo_versions()``，
        任一轴失败即整体失败。
        """
        result = self._sdk.get_servo_version(axis)
        code = result[0] if isinstance(result, (tuple, list)) and result else None
        if code == 10:
            # UxbusState.INVALID=10：读取关节版本返回 code 10 时是控制器
            # 返回错误，停止状态和断使能不会影响读取关节版本。提示操作员
            # 检查控制器错误状态，避免误判为需要使能或断使能。
            raise DeviceReadError(
                f"get_servo_version({axis}) failed with code 10; the controller "
                "returned an error while reading the servo version. Stopped and "
                "disabled states do not prevent reading servo versions; check "
                "the controller error state (error_code/warn_code), resolve any "
                "controller error, and retry",
                stage="sdk",
            )
        payload = _require_code(
            result,
            what=f"get_servo_version({axis})",
            hint=_READ_ERROR_HINT,
        )
        return AxisVersion(
            axis=axis,
            version=_version_from_string(
                payload,
                what=f"servo axis {axis}",
                hint=_READ_ERROR_HINT,
            ),
        )

    def read_servo_versions(self) -> tuple[AxisVersion, ...]:
        """逐轴读取关节驱动版本。

        SDK 的 ``get_servo_version`` 一次只返回一个轴；这里按 ``axis`` 依次
        读取 1..N。任一轴返回非 0 或不可解析即失败，不跳过、不猜测。
        """
        axis_count = self.read_axis_count()
        return tuple(self.read_servo_version(axis) for axis in range(1, axis_count + 1))

    def read_end_io_version(self) -> Version:
        """读取末端板版本；``'*.*.*'`` 视为读取失败。"""
        payload = _require_code(
            self._sdk.get_tgpio_version(),
            what="get_tgpio_version",
            hint=_READ_ERROR_HINT,
        )
        return _version_from_string(
            payload,
            what="end io version",
            hint=_READ_ERROR_HINT,
        )

    def read_raw_power_board_version(self) -> Any:
        """返回 ``get_power_board_version`` 的原始 ``(code, [6 个整数])``。

        仅用于诊断脚本保留原始返回值；正式流程使用
        ``read_power_and_safe_versions()``。
        """
        return self._resolve_power_board_reader()()

    def read_power_and_safe_versions(self) -> tuple[Version, Version]:
        """读取电源与安全板版本，返回 ``(power, safe)``。

        SDK 返回 6 个整数：前三位是电源，后三位是安全。
        ``get_power_board_version`` 不在包装类上（包装类只有
        ``get_base_board_version``），实际定义在 ``api.arm``，必须经
        ``sdk.arm`` 调用；缺失时给出明确错误，不让 ``AttributeError`` 逃逸。
        """
        reader = self._resolve_power_board_reader()
        payload = _require_code(
            reader(),
            what="get_power_board_version",
        )
        if not isinstance(payload, (tuple, list)) or len(payload) != _POWER_BOARD_FIELDS:
            raise DeviceReadError(
                f"get_power_board_version returned {payload!r}, expected 6 integers",
                stage="sdk",
            )
        values: list[int] = []
        for part in payload:
            if isinstance(part, bool) or not isinstance(part, int):
                raise DeviceReadError(
                    f"get_power_board_version contains a non-integer part: {payload!r}",
                    stage="sdk",
                )
            values.append(part)
        power = Version.parse(".".join(str(part) for part in values[:3]))
        safe = Version.parse(".".join(str(part) for part in values[3:]))
        return power, safe

    def read_driver_versions(self) -> DeviceVersions:
        """读取四类驱动板版本（不含固件与 Studio）。"""
        power, safe = self.read_power_and_safe_versions()
        return DeviceVersions(
            servo=self.read_servo_versions(),
            end_io=self.read_end_io_version(),
            safe=safe,
            pwr=power,
        )

    @staticmethod
    def _require_sn(value: Any, *, what: str) -> str:
        """校验 SN 为非空字符串；空值或 ``XX0000`` 开头由上层策略阻断。"""
        if not isinstance(value, str) or not value.strip():
            raise DeviceReadError(f"{what} is empty or not a string: {value!r}", stage="sdk")
        return value.strip()

    def _resolve_power_board_reader(self) -> Any:
        """解析 ``get_power_board_version`` 的调用目标。

        优先用 ``sdk.arm``（实际定义位置），回退到 ``sdk`` 本身，兼容后续
        SDK 把它提到包装类上的情况。两者都没有时抛 ``DeviceReadError``。
        """
        arm = getattr(self._sdk, "arm", None)
        for candidate in (arm, self._sdk):
            if candidate is None:
                continue
            reader = getattr(candidate, "get_power_board_version", None)
            if callable(reader):
                return reader
        raise DeviceReadError(
            "get_power_board_version is not available on the SDK object or its .arm",
            stage="sdk",
        )


__all__ = ["SdkLike", "XArmSdkAdapter"]
