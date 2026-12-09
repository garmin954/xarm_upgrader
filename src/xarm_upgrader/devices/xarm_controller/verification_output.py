"""重启后复检使用的 CO0 临时输出控制。

实机结论（2026-12-07，XI1305 + DG1000，固件 2.8.2）：

* 重启后控制器通常处于 state=4、未使能；此时 ``get_servo_version()`` 与
  ``get_tgpio_version()`` 返回 code 10，六类复检会失败。
* 把控制器可配置输出 CO0 置高后，**不需要使能电机**，servo 6 轴与
  end_io 版本都会恢复可读；置高后约 1.2s 内 servo 可读，end_io 紧随其后。
* ``set_cgpio_digital()`` 在 state=4 可能返回 code 1，但命令实际生效；
  是否成功必须以 rich 上报回读为准，不能只看返回码。
* 复检结束必须把 CO0 恢复到进入时的值；不能把输出留在高电平。

本模块只做 CO0 读写与回读，不调用 ``motion_enable``、``set_mode``、
``set_state`` 或任何运动接口。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from xarm_upgrader.domain.exceptions import DeviceReadError, VerificationError

#: CO0 在控制器输出中的编号。
CO_INDEX = 0
#: SDK 的“通用输出”功能编号；其它编号说明 CO0 被配置成特殊功能，不能手写。
CO_FUNCTION_GENERAL_OUTPUT = 0
#: 等待 CO0 回读的时限。
CO_READBACK_TIMEOUT_S = 10.0
#: 回读轮询间隔。
CO_READBACK_POLL_S = 0.5


class Co0VerificationOutput:
    """通过 SDK 临时置高 CO0，并在结束后恢复原值。"""

    def __init__(
        self,
        sdk: Any,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        readback_timeout_s: float = CO_READBACK_TIMEOUT_S,
        poll_s: float = CO_READBACK_POLL_S,
    ) -> None:
        self._sdk = sdk
        self._clock = clock
        self._sleep = sleep
        self._readback_timeout_s = readback_timeout_s
        self._poll_s = poll_s
        self._original: int | None = None
        self._set = False

    def set_high(self) -> None:
        """保存 CO0 原值并置高；已高时只记录，不重复写。

        写入前必须确认 GPIO 模块正常且 CO0 是“通用输出”。写命令返回 code 1
        不代表失败：真机在 state=4 会返回 1 但输出仍会生效，因此以回读为准。
        """
        if self._set:
            return
        state = self._read_state()
        if state["module_state"] != 0 or state["module_error"] != 0:
            raise DeviceReadError(
                "controller GPIO module is not normal: "
                f"state={state['module_state']!r}, error={state['module_error']!r}",
                stage="verification-co0",
            )
        if state["co0_function"] != CO_FUNCTION_GENERAL_OUTPUT:
            raise DeviceReadError(
                "CO0 is not configured as a general output: "
                f"function={state['co0_function']!r}; expected "
                f"{CO_FUNCTION_GENERAL_OUTPUT}",
                stage="verification-co0",
            )

        self._original = int(state["co0"])
        # 先标记“已介入”，确保即使下面的写或回读失败，调用方仍会执行恢复。
        self._set = True
        if self._original == 1:
            return

        try:
            code = self._sdk.set_cgpio_digital(CO_INDEX, 1, sync=False)
        except Exception as exc:  # SDK 写异常类型不稳定，统一转领域错误
            raise DeviceReadError(
                f"cannot set CO0 high: {exc}",
                stage="verification-co0",
                cause=exc,
            ) from exc
        if not self._wait_for_value(1):
            raise DeviceReadError(
                f"CO0 did not read back high within {self._readback_timeout_s:.1f}s "
                f"(sdk code={code!r})",
                stage="verification-co0",
            )

    def reopen(self) -> None:
        """把 CO0 拉低再拉高，重新打开 servo/end_io 版本读取窗口。

        真机在读取身份后窗口会关闭；预检 CO0 辅助必须在身份读取完成后
        调用本方法。两个电平都以回读为准，且不改变 ``restore()`` 保存的
        原值。
        """
        if not self._set or self._original is None:
            raise VerificationError(
                "CO0 must be set high before it can be reopened",
                stage="verification-co0",
            )
        for value in (0, 1):
            try:
                code = self._sdk.set_cgpio_digital(CO_INDEX, value, sync=False)
            except Exception as exc:  # SDK 写异常类型不稳定，统一转领域错误
                raise DeviceReadError(
                    f"cannot reopen CO0 at {value}: {exc}",
                    stage="verification-co0",
                    cause=exc,
                ) from exc
            if not self._wait_for_value(value):
                raise DeviceReadError(
                    f"CO0 did not read back {value} within "
                    f"{self._readback_timeout_s:.1f}s (sdk code={code!r})",
                    stage="verification-co0",
                )

    def restore(self) -> None:
        """把 CO0 恢复到进入时的值；可重复调用。

        只要尝试过写 CO0，就必须重新下发原值：命令可能延迟生效，不能因为
        当前回读恰好等于原值就跳过。
        """
        if not self._set or self._original is None:
            return

        try:
            code = self._sdk.set_cgpio_digital(CO_INDEX, self._original, sync=False)
        except Exception as exc:  # SDK 写异常类型不稳定，统一转领域错误
            raise VerificationError(
                f"cannot restore CO0 to {self._original}: {exc}",
                stage="verification-co0",
                cause=exc,
            ) from exc
        if not self._wait_for_value(self._original):
            raise VerificationError(
                f"CO0 could not be restored to {self._original} within "
                f"{self._readback_timeout_s:.1f}s (sdk code={code!r})",
                stage="verification-co0",
            )
        self._set = False

    def _read_state(self) -> dict[str, Any]:
        """优先读 rich 上报，回退到 ``get_cgpio_state()``。"""
        report = self._report_data()
        if report is not None:
            try:
                configuring = int(report.cgpio_digital_output_configuration_io_status)
                functions = report.cgpio_digital_output_io_config
                module_state = int(report.cgpio_module_status)
                module_error = int(report.cgpio_module_error_code)
            except (AttributeError, TypeError, ValueError) as exc:
                raise DeviceReadError(
                    f"rich report does not expose CGPIO fields: {exc}",
                    stage="verification-co0",
                    cause=exc,
                ) from exc
            if not isinstance(functions, (list, tuple)) or len(functions) <= CO_INDEX:
                raise DeviceReadError(
                    f"cgpio output function list is invalid: {functions!r}",
                    stage="verification-co0",
                )
            return {
                "co0": (configuring >> CO_INDEX) & 1,
                "co0_function": int(functions[CO_INDEX]),
                "module_state": module_state,
                "module_error": module_error,
            }

        try:
            code, states = self._sdk.get_cgpio_state()
        except Exception as exc:  # SDK 读取异常类型不稳定，统一转领域错误
            raise DeviceReadError(
                f"cannot read controller GPIO state: {exc}",
                stage="verification-co0",
                cause=exc,
            ) from exc
        if code != 0:
            raise DeviceReadError(
                f"get_cgpio_state returned code {code!r}",
                stage="verification-co0",
            )
        if not isinstance(states, (list, tuple)) or len(states) < 12:
            raise DeviceReadError(
                f"get_cgpio_state returned an unexpected structure: {states!r}",
                stage="verification-co0",
            )
        functions = states[11]
        if not isinstance(functions, (list, tuple)) or len(functions) <= CO_INDEX:
            raise DeviceReadError(
                f"cgpio output function list is invalid: {functions!r}",
                stage="verification-co0",
            )
        return {
            "co0": (states[5] >> CO_INDEX) & 1,
            "co0_function": int(functions[CO_INDEX]),
            "module_state": states[0],
            "module_error": states[1],
        }

    def _report_data(self) -> Any | None:
        arm = getattr(self._sdk, "arm", None)
        return getattr(arm, "report_data", None) if arm is not None else None

    def _wait_for_value(self, expected: int) -> bool:
        """轮询 rich 上报，直到 CO0 等于期望值或超时。"""
        started = self._clock()
        while True:
            try:
                if self._read_state()["co0"] == expected:
                    return True
            except DeviceReadError:
                pass
            if self._clock() - started >= self._readback_timeout_s:
                return False
            self._sleep(self._poll_s)


__all__ = ["Co0VerificationOutput"]
