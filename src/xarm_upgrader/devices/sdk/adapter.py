"""xArm SDK 只读适配器。

把 ``XArmAPI`` 的原始 tuple/list 返回值转换成领域模型，业务层不接触 SDK
结构。本模块只做读取，不调用任何写接口，也不隐式 ``clean_error()``。

已核实的读取方式（SDK 1.18.11，见 ``docs/MODULES.md``）：

* 固件版本：``xarm.version_number`` → ``(major, minor, revision)``；
* 关节驱动：``xarm.get_servo_version(i)`` → ``(code, "x.y.z")``，逐轴读取；
* 末端驱动：``xarm.get_tgpio_version()`` → ``(code, "x.y.z")``；
* 电源/安全：``xarm.get_power_board_version()`` → ``(code, [6 个整数])``，
  前三位为电源、后三位为安全；
* 机械臂 SN / 控制盒 SN / 轴数 / 机型：属性读取。

所有返回值必须 ``code == 0`` 且内容可解析，否则抛 ``DeviceReadError``；
``'*.*.*'`` 不能当作“该轴不存在”以外的含义使用。
"""

from __future__ import annotations

from typing import Any, Protocol

from xarm_upgrader.domain.exceptions import DeviceReadError
from xarm_upgrader.domain.models.device import AxisVersion, DeviceVersions
from xarm_upgrader.domain.models.version import Version

_POWER_BOARD_FIELDS = 6
_ABSENT_VERSION = "*.*.*"


class SdkLike(Protocol):
    """适配器需要的 SDK 只读接口子集。

    真实实现是 ``xarm.XArmAPI``；测试可提供同样形状的假对象。
    """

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


def _version_from_string(value: Any, *, what: str) -> Version:
    """把 SDK 返回的版本字符串转换成 ``Version``；不可解析即报错。"""
    if not isinstance(value, str):
        raise DeviceReadError(
            f"{what} is not a string: {value!r}",
            stage="sdk",
        )
    version = Version.try_parse(value)
    if not version.is_parseable:
        raise DeviceReadError(
            f"{what} is not a parseable version: {value!r}",
            stage="sdk",
        )
    return version


def _require_code(result: Any, *, what: str) -> Any:
    """校验 ``(code, payload)`` 的 code 为 0，并返回 payload。"""
    if not isinstance(result, (tuple, list)) or len(result) < 2:
        raise DeviceReadError(
            f"{what} returned an unexpected structure: {result!r}",
            stage="sdk",
        )
    code = result[0]
    if code != 0:
        raise DeviceReadError(
            f"{what} failed with code {code!r}",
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
        """绑定一台设备上已经连接好的 SDK 对象。

        适配器只保存引用并转发只读调用，不负责连接、断开、重连或清理
        错误状态；这些生命周期操作由调用方（如 ``XArmControllerSession``）
        管理。这样适配器本身不产生副作用，测试也可以直接传入假 SDK。

        参数:
            sdk: 已连接并完成初始化的 xArm SDK 对象。真实实现是
                ``xarm.XArmAPI``；测试中可传入满足 ``SdkLike`` 协议、
                具有相同只读属性和方法的假对象。
        """
        # 只持有 SDK 引用，不接管其连接生命周期；所有读取方法都通过该引用转发。
        self._sdk = sdk

    def read_firmware_version(self) -> Version:
        """读取控制器固件版本。"""
        return _version_from_triple(self._sdk.version_number, what="version_number")

    def read_arm_sn(self) -> str:
        """读取机械臂完整序列号。

        注意：``xarm.sn`` 属性返回的是**机型**（如 ``XI1305``），来自版本串
        解析（``base.py:487``），不是 14 位序列号。完整序列号必须调用
        ``get_robot_sn()``，它会同时刷新 ``_robot_sn`` 与
        ``_control_box_sn``（``base.py:2201-2212``）。
        """
        return self._read_sn_via(get_robot_sn=True, what="get_robot_sn")

    def read_control_box_sn(self) -> str:
        """读取控制盒完整序列号。

        同样必须经 ``get_robot_sn()`` 读取；``control_box_sn`` 属性在版本串
        解析路径下只有机型（如 ``DG1000``）。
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

    def read_servo_version(self, axis: int) -> AxisVersion:
        """读取单个关节轴的驱动版本。

        供诊断脚本逐轴报错使用；正式升级流程仍走 ``read_servo_versions()``，
        任一轴失败即整体失败。
        """
        result = self._sdk.get_servo_version(axis)
        code = result[0] if isinstance(result, (tuple, list)) and result else None
        if code == 10:
            # UxbusState.INVALID=10：真机在急停/未使能状态下读关节版本会返回
            # code 10。直接给操作者可执行的提示，避免误判成烧写失败。
            raise DeviceReadError(
                f"get_servo_version({axis}) failed with code 10; the controller "
                "cannot read servo versions in this state (emergency stop or not "
                "enabled). Enable the arm, then disable it from the controller/"
                "Studio (motion enable off) without pressing the emergency stop, "
                "and retry",
                stage="sdk",
            )
        payload = _require_code(result, what=f"get_servo_version({axis})")
        return AxisVersion(
            axis=axis,
            version=_version_from_string(payload, what=f"servo axis {axis}"),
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
        payload = _require_code(self._sdk.get_tgpio_version(), what="get_tgpio_version")
        return _version_from_string(payload, what="end io version")

    def read_raw_power_board_version(self) -> Any:
        """返回 ``get_power_board_version`` 的原始 ``(code, [6 个整数])``。

        仅用于诊断脚本保留原始返回值；正式流程使用
        ``read_power_and_safe_versions()``。
        """
        return self._resolve_power_board_reader()()

    def read_power_and_safe_versions(self) -> tuple[Version, Version]:
        """读取电源与安全板版本，返回 ``(power, safe)``。

        SDK 返回 6 个整数：前三位是电源，后三位是安全。

        ``get_power_board_version`` 不在 ``XArmAPI`` 包装类上（包装类
        只有 ``get_base_board_version``），实际定义在 ``xarm/x3/xarm.py``，
        必须经 ``api.arm`` 调用；这里优先用 ``sdk.arm``，并对缺失方法给出
        明确错误，而不是让 ``AttributeError`` 逃逸。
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

        优先用 ``sdk.arm``（SDK 1.18.11 的实际定义位置），回退到 ``sdk``
        本身，兼容后续 SDK 把它提到包装类上的情况。两者都没有时抛
        ``DeviceReadError``，不抛出 ``AttributeError``。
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
