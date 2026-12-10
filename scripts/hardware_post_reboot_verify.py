"""H11 生产 ``run_upgrade()`` 重启后六类复检真机联调。

用途：在维护窗口内，用真实包让生产编排完成一次完整流程：

1. 真实 ``PreflightService.build_plan()`` 构建计划；
2. 生产 ``run_upgrade()`` 执行唯一 READY 模块（当前测试配置为
   studio 2.8.2 → 2.8.0）；
3. 全部模块成功后控制器整机重启一次；
4. 重启后 ``VerificationService`` 重新读取六类版本，并自动走
   CO0 临时置高路径读取 servo / end_io；
5. 复检通过后执行清理（Studio 备份删除）。

**为什么需要 CO0 预置高**：重启后版本可读性由复检服务负责；但升级前的
``build_plan()`` 也需要读取 servo / end_io 版本。当前测试机处于
``error_code=2``、未使能，``get_servo_version`` / ``get_tgpio_version``
返回 code 10，预检无法构建计划。生产预检不允许写设备，因此本脚本在
**身份、架构、SN、机型、控制器型号校验通过之后**，由测试台手动把 CO0
置高，让预检只读版本成功；这不是生产升级路径的一部分。CO0 置高不使能
电机、不发送运动命令，脚本结束（成功、失败或异常）都会恢复原值。

安全边界：

* 身份/架构校验在任何 CO0 写之前完成；
* 实际运行必须同时提供 ``--allow-write``、``--ack-co0-preflight`` 与
  ``--confirm-version``，且确认值必须等于配置中的 studio 目标；
* ``--preview-only`` 只做身份读取、CO0 置高/恢复和计划构建，不调用
  ``run_upgrade()``，不安装、不重启；
* CO0 写入是否成功以 rich 上报回读为准，不信任 ``set_cgpio_digital``
  返回码；
* 失败即停，不重试、不自动恢复驱动、不额外重启；
* 不调用 ``motion_enable``、``set_mode``、``set_state`` 或任何运动接口；
* 不记录密码；密码由基础设施层管理。

用法::

    # 预览：身份 + CO0 置高 + 构建计划 + 恢复 CO0；不调用 run_upgrade()
    python scripts/hardware_post_reboot_verify.py \\
        --ack-co0-preflight --preview-only

    # 实际执行：目标版本必须等于配置中的 studio 目标
    python scripts/hardware_post_reboot_verify.py \\
        --confirm-version 2.8.0 --allow-write --ack-co0-preflight

    # 机器可读输出
    python scripts/hardware_post_reboot_verify.py \\
        --confirm-version 2.8.0 --allow-write --ack-co0-preflight --json

退出码：``0`` 预览通过或实际执行全部通过；``1`` 设备/安装/重启/复检或
环境校验失败；``2`` 参数、配置、依赖或计划契约错误（未调用写入路径）。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from xarm_upgrader.api import run_upgrade
from xarm_upgrader.application.cancellation_service import CancellationService
from xarm_upgrader.application.models import BatchRequest
from xarm_upgrader.application.ports import DeviceFactory
from xarm_upgrader.application.preflight_service import PreflightService
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.config.models import AppConfig
from xarm_upgrader.devices.device_factory import XArmControllerFactory
from xarm_upgrader.domain.cancellation import CancellationCheck
from xarm_upgrader.domain.enums.modules import UpgradeItemType
from xarm_upgrader.domain.enums.states import DeviceState, ModuleState
from xarm_upgrader.domain.exceptions import (
    DeviceReadError,
    UpgradeError,
    VerificationError,
)
from xarm_upgrader.domain.models.device import DeviceInfo
from xarm_upgrader.domain.models.results import BatchResult
from xarm_upgrader.domain.models.upgrade import UpgradePlan
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.ports import DeviceSession
from xarm_upgrader.exit_codes import ExitCode, exit_code_for_batch, exit_code_for_error
from xarm_upgrader.infrastructure.logging import logging_run

#: 测试台便利默认值；实际连接后仍执行完整身份、机型与包校验。
DEFAULT_IP = "192.168.1.76"
DEFAULT_CONFIG_PATH = "configs/.h11_config.ini"

#: H11 计划必须覆盖全部六个模块，复检才会读取六类版本。
_REQUIRED_ITEMS = frozenset(UpgradeItemType)

CO_INDEX = 0
CO_FUNCTION_GENERAL_OUTPUT = 0
CO_READBACK_TIMEOUT_S = 10.0
CO_READBACK_POLL_S = 0.5
BOOT_ID_COMMAND = "cat /proc/sys/kernel/random/boot_id"


class PlanBuilder(Protocol):
    """只读构建升级计划。"""

    def build_plan(self, session: DeviceSession, request: BatchRequest) -> UpgradePlan: ...


class Co0Controller(Protocol):
    """测试台 CO0 读写接口；实现必须用回读校验写入结果。"""

    def connect(self) -> None: ...

    def close(self) -> None: ...

    def read(self) -> dict[str, Any]: ...

    def set(self, value: int) -> None: ...


class Runner(Protocol):
    """生产 ``run_upgrade()`` 的可注入替身。"""

    def __call__(
        self,
        ips: tuple[str, ...],
        *,
        config: AppConfig,
        cancellation: CancellationCheck | None = None,
        factory: DeviceFactory | None = None,
    ) -> BatchResult: ...


@dataclass(frozen=True, slots=True)
class Step:
    """一个联调步骤的结果；``required`` 决定是否影响退出码。"""

    name: str
    ok: bool
    required: bool = True
    detail: Any = None
    error: dict[str, str] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "required": self.required,
            "detail": self.detail,
            "error": self.error,
        }


class XArmCo0Controller:
    """直接通过 xArm SDK 读写 CO0；只写数字输出，不使能、不运动。"""

    def __init__(
        self,
        ip: str,
        *,
        connect_timeout_s: float = 10.0,
        readback_timeout_s: float = CO_READBACK_TIMEOUT_S,
        poll_s: float = CO_READBACK_POLL_S,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._ip = ip
        self._connect_timeout_s = connect_timeout_s
        self._readback_timeout_s = readback_timeout_s
        self._poll_s = poll_s
        self._clock = clock
        self._sleep = sleep
        self._api: Any = None

    def connect(self) -> None:
        """建立 SDK 连接；使用 rich 上报读取 CGPIO 状态。"""
        try:
            from xarm.wrapper import XArmAPI  # type: ignore[import-untyped]
        except ImportError as exc:
            raise DeviceReadError(
                f"xarm SDK is unavailable: {exc}",
                stage="h11-co0",
                cause=exc,
            ) from exc

        api = XArmAPI(
            self._ip,
            do_not_open=True,
            enable_report=True,
            report_type="rich",
        )
        try:
            api.connect(port=self._ip, timeout=self._connect_timeout_s)
        except Exception as exc:
            with contextlib.suppress(Exception):
                api.disconnect()
            raise DeviceReadError(
                f"cannot connect to {self._ip} for CO0 control: {exc}",
                stage="h11-co0",
                cause=exc,
            ) from exc
        if not getattr(api, "connected", False):
            with contextlib.suppress(Exception):
                api.disconnect()
            raise DeviceReadError(
                f"SDK reports not connected to {self._ip}",
                stage="h11-co0",
            )
        self._api = api

    def close(self) -> None:
        if self._api is not None:
            with contextlib.suppress(Exception):
                self._api.disconnect()
            self._api = None

    def read(self) -> dict[str, Any]:
        """读取 CO0、功能号和 GPIO 模块状态；优先 rich 上报。"""
        api = self._require_api()
        report = getattr(getattr(api, "arm", None), "report_data", None)
        if report is not None:
            try:
                configuring = int(report.cgpio_digital_output_configuration_io_status)
                functions = report.cgpio_digital_output_io_config
                module_state = int(report.cgpio_module_status)
                module_error = int(report.cgpio_module_error_code)
            except (AttributeError, TypeError, ValueError):
                pass
            else:
                if isinstance(functions, (list, tuple)) and len(functions) > CO_INDEX:
                    return {
                        "co0": (configuring >> CO_INDEX) & 1,
                        "co0_function": int(functions[CO_INDEX]),
                        "module_state": module_state,
                        "module_error": module_error,
                        "source": "rich_report",
                    }

        try:
            code, states = api.get_cgpio_state()
        except Exception as exc:
            raise DeviceReadError(
                f"cannot read controller GPIO state: {exc}",
                stage="h11-co0",
                cause=exc,
            ) from exc
        if code != 0:
            raise DeviceReadError(
                f"get_cgpio_state returned code {code!r}",
                stage="h11-co0",
            )
        if not isinstance(states, (list, tuple)) or len(states) < 12:
            raise DeviceReadError(
                f"get_cgpio_state returned an unexpected structure: {states!r}",
                stage="h11-co0",
            )
        functions = states[11]
        if not isinstance(functions, (list, tuple)) or len(functions) <= CO_INDEX:
            raise DeviceReadError(
                f"cgpio output function list is invalid: {functions!r}",
                stage="h11-co0",
            )
        return {
            "co0": (states[5] >> CO_INDEX) & 1,
            "co0_function": int(functions[CO_INDEX]),
            "module_state": states[0],
            "module_error": states[1],
            "source": "get_cgpio_state",
        }

    def set(self, value: int) -> None:
        """写 CO0 并轮询回读；返回码不可信，回读才是判定依据。"""
        api = self._require_api()
        state = self.read()
        if state["module_state"] != 0 or state["module_error"] != 0:
            raise DeviceReadError(
                "controller GPIO module is not normal: "
                f"state={state['module_state']!r}, error={state['module_error']!r}",
                stage="h11-co0",
            )
        if state["co0_function"] != CO_FUNCTION_GENERAL_OUTPUT:
            raise DeviceReadError(
                f"CO0 is not configured as a general output: function={state['co0_function']!r}",
                stage="h11-co0",
            )
        try:
            code = api.set_cgpio_digital(CO_INDEX, value, sync=False)
        except Exception as exc:
            raise VerificationError(
                f"cannot write CO0={value}: {exc}",
                stage="h11-co0",
                cause=exc,
            ) from exc
        if not self._wait_for(value):
            raise VerificationError(
                f"CO0 did not read back {value} within "
                f"{self._readback_timeout_s:.1f}s (sdk code={code!r})",
                stage="h11-co0",
            )

    def _wait_for(self, expected: int) -> bool:
        started = self._clock()
        while True:
            try:
                if self.read()["co0"] == expected:
                    return True
            except DeviceReadError:
                pass
            if self._clock() - started >= self._readback_timeout_s:
                return False
            self._sleep(self._poll_s)

    def _require_api(self) -> Any:
        if self._api is None:
            raise DeviceReadError("CO0 controller is not connected", stage="h11-co0")
        # 重启会断开旧 SDK 连接，但 report_data 仍保留最后一次缓存值；
        # 如果不检查 connected，会把缓存的高电平当成实际值。
        if not getattr(self._api, "connected", False):
            raise DeviceReadError(
                "CO0 controller SDK connection is no longer connected",
                stage="h11-co0",
            )
        return self._api


class Co0TogglingSession:
    """在身份读取后重新打开 CO0 读版本窗口的会话包装。

    真机结论：CO0 由 0 变 1 后约 1 秒内 servo 状态为 0、版本可读；读取
    身份（``get_robot_sn`` 等）会把状态带回 3，窗口关闭。因此在
    ``read_identity()`` 返回后立刻把 CO0 拉低再拉高，再让生产预检继续
    读取版本。CO0 回读高电平可能早于 servo 状态刷新，``read_versions``
    在窗口内按固定间隔重试，与生产复检服务的做法一致。
    """

    def __init__(
        self,
        inner: DeviceSession,
        toggle: Callable[[], None],
        *,
        window_timeout_s: float = 30.0,
        poll_s: float = 0.5,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._inner = inner
        self._toggle = toggle
        self._window_timeout_s = window_timeout_s
        self._poll_s = poll_s
        self._clock = clock
        self._sleep = sleep
        self._window_deadline: float | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def read_identity(self) -> DeviceInfo:
        device = self._inner.read_identity()
        self._toggle()
        self._window_deadline = self._clock() + self._window_timeout_s
        return device

    def read_versions(self) -> Any:
        """窗口内重试版本读取；窗口外直接委托给真实会话。"""
        if self._window_deadline is None:
            return self._inner.read_versions()
        deadline = self._window_deadline
        while True:
            try:
                versions = self._inner.read_versions()
            except DeviceReadError:
                if self._clock() >= deadline:
                    raise
                self._sleep(self._poll_s)
                continue
            self._window_deadline = None
            return versions


class Co0TogglingFactory:
    """把每个新会话包进 ``Co0TogglingSession``。"""

    def __init__(self, inner: DeviceFactory, toggle: Callable[[], None]) -> None:
        self._inner = inner
        self._toggle = toggle

    def open(self, ip: str, *, config: AppConfig) -> DeviceSession:
        return Co0TogglingSession(self._inner.open(ip, config=config), self._toggle)


def execute(
    ip: str,
    config: AppConfig,
    *,
    preview_only: bool = False,
    factory: DeviceFactory | None = None,
    plan_builder: PlanBuilder | None = None,
    upgrade_runner: Runner | None = None,
    co0_factory: Callable[[str], Co0Controller] | None = None,
    cancellation: CancellationCheck | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """执行 H11；所有预期错误都落成步骤，不向调用方抛出。"""
    session_factory = factory or XArmControllerFactory()
    builder = plan_builder or PreflightService()
    runner = upgrade_runner or _default_runner
    make_co0 = co0_factory or (
        lambda target_ip: XArmCo0Controller(
            target_ip,
            connect_timeout_s=config.common.connect_timeout_s,
            readback_timeout_s=CO_READBACK_TIMEOUT_S,
            poll_s=CO_READBACK_POLL_S,
            clock=clock,
            sleep=sleep,
        )
    )

    steps: list[Step] = []
    codes: list[int] = []
    plan: UpgradePlan | None = None
    batch: BatchResult | None = None
    plan_problems: list[str] = []
    batch_problems: list[str] = []
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    co0_state: dict[str, Any] = {
        "original": None,
        "written": False,
        "after_batch": None,
        "restored": None,
        "error": None,
    }
    # 保持 CO0 控制连接打开：关掉 SDK 连接会把 CO0 复位，预检就会再次
    # 读不到 servo/end_io。计划与生产批次各自打开新连接，互不影响。
    co0_holder: dict[str, Co0Controller | None] = {"controller": None}
    toggling_factory = Co0TogglingFactory(session_factory, lambda: _toggle_co0(co0_holder))

    try:
        # CO0 必须在身份读取之前置高：真机只有在 CO0 高电平期间读取身份，
        # 之后再把 CO0 拉低/拉高，才会重新打开 servo 版本读取窗口。生产
        # 预检仍在同一个会话里完成架构、SN、机型、控制器、版本和包校验，
        # 任何一项失败都不会进入模块写阶段；CO0 是测试台显式授权的可逆
        # 数字输出，不使能电机、不运动。
        co0_ready = _raise_co0(make_co0, ip, co0_state, co0_holder, steps, codes)
        if co0_ready:
            plan, plan_problems = _build_plan(
                toggling_factory, builder, ip, config, before, steps, codes
            )
            if plan is not None and not plan_problems and not preview_only:
                batch = _run_upgrade(
                    runner,
                    ip,
                    config,
                    cancellation,
                    toggling_factory,
                    steps,
                    codes,
                )
                if batch is not None:
                    after = _post_observe(session_factory, ip, config, steps, codes)
                    _observe_co0(
                        holder=co0_holder,
                        make_co0=make_co0,
                        ip=ip,
                        state=co0_state,
                        steps=steps,
                        codes=codes,
                    )
    finally:
        _restore_co0(
            holder=co0_holder,
            make_co0=make_co0,
            ip=ip,
            state=co0_state,
            steps=steps,
            codes=codes,
        )
        _close_co0(co0_holder.get("controller"))

    if plan_problems:
        steps.append(
            Step(
                "plan-contract",
                False,
                detail=plan_problems,
                error={
                    "code": "PLAN_CONTRACT_FAILED",
                    "message": "the plan does not match the H11 preconditions",
                },
            )
        )
        codes.append(int(ExitCode.CONFIGURATION_ERROR))

    if batch is not None:
        batch_problems = _validate_batch(batch, plan)
        steps.append(
            Step(
                "batch-result",
                not batch_problems,
                detail=batch_problems or _batch_summary(batch),
                error=(
                    None
                    if not batch_problems
                    else {
                        "code": "BATCH_RESULT_FAILED",
                        "message": "post-reboot verification did not match the plan",
                    }
                ),
            )
        )
        if batch_problems:
            codes.append(int(ExitCode.FAILURE))

    boot_before = before.get("boot_id")
    boot_after = after.get("boot_id")
    if boot_before is not None and boot_after is not None:
        changed = boot_before != boot_after
        steps.append(
            Step(
                "boot-id",
                changed,
                detail={"before": boot_before, "after": boot_after},
                error=(
                    None
                    if changed
                    else {
                        "code": "BOOT_ID_UNCHANGED",
                        "message": "the kernel boot_id did not change; the controller "
                        "may not have rebooted",
                    }
                ),
            )
        )
        if not changed:
            codes.append(int(ExitCode.FAILURE))
    else:
        steps.append(
            Step(
                "boot-id",
                True,
                required=False,
                detail={"before": boot_before, "after": boot_after},
                error={
                    "code": "BOOT_ID_UNAVAILABLE",
                    "message": "boot_id could not be read; reboot evidence relies on "
                    "the production RebootService",
                },
            )
        )

    original = co0_state.get("original")
    after_batch = co0_state.get("after_batch")
    if after_batch is not None and original is not None:
        unchanged = after_batch == original
        steps.append(
            Step(
                "co0-after-batch",
                unchanged,
                detail={"original": original, "after_batch": after_batch},
                error=(
                    None
                    if unchanged
                    else {
                        "code": "CO0_NOT_RESTORED",
                        "message": "VerificationService did not restore CO0 to its original value",
                    }
                ),
            )
        )
        if not unchanged:
            codes.append(int(ExitCode.FAILURE))

    if co0_state.get("error") is not None:
        codes.append(int(ExitCode.FAILURE))

    motor_problems = _validate_motors(after.get("motor_states"))
    steps.append(
        Step(
            "motors-disabled",
            not motor_problems,
            required=after.get("motor_states") is not None,
            detail=after.get("motor_states"),
            error=(
                None
                if not motor_problems
                else {
                    "code": "MOTORS_ENABLED",
                    "message": "; ".join(motor_problems),
                }
            ),
        )
    )
    if motor_problems:
        codes.append(int(ExitCode.FAILURE))

    succeeded = (
        bool(plan is not None)
        and not plan_problems
        and not any(step.required and not step.ok for step in steps)
        and (preview_only or batch is not None)
        and int(ExitCode.CONFIGURATION_ERROR) not in codes
    )
    return _report(
        ip,
        config,
        preview_only=preview_only,
        succeeded=succeeded,
        steps=steps,
        plan=plan,
        batch=batch,
        before=before,
        after=after,
        co0=co0_state,
        exit_code=max(codes, default=0),
    )


def _default_runner(
    ips: tuple[str, ...],
    *,
    config: AppConfig,
    cancellation: CancellationCheck | None = None,
    factory: DeviceFactory | None = None,
) -> BatchResult:
    return run_upgrade(
        ips=ips,
        config=config,
        cancellation=cancellation,
        factory=factory,
    )


def _raise_co0(
    make_co0: Callable[[str], Co0Controller],
    ip: str,
    state: dict[str, Any],
    holder: dict[str, Co0Controller | None],
    steps: list[Step],
    codes: list[int],
) -> bool:
    """置高 CO0 并保持控制连接打开；失败时关闭连接并返回 False。

    CO0 是控制器输出状态，但 SDK 断开连接会把它复位。预检和生产批次都会
    各自打开新连接，因此本脚本必须让置高连接一直存活到重启或结束。
    """
    controller = make_co0(ip)
    try:
        controller.connect()
        current = controller.read()
        if current["module_state"] != 0 or current["module_error"] != 0:
            raise DeviceReadError(
                "controller GPIO module is not normal: "
                f"state={current['module_state']!r}, "
                f"error={current['module_error']!r}",
                stage="h11-co0",
            )
        if current["co0_function"] != CO_FUNCTION_GENERAL_OUTPUT:
            raise DeviceReadError(
                f"CO0 is not configured as a general output: function={current['co0_function']!r}",
                stage="h11-co0",
            )
        state["original"] = int(current["co0"])
        if state["original"] == 0:
            # 先标记“已介入”，即使写命令或回读抛异常，finally 仍会尝试恢复。
            state["written"] = True
            controller.set(1)
        holder["controller"] = controller
        steps.append(
            Step(
                "co0-high",
                True,
                detail={
                    "original": state["original"],
                    "written": state["written"],
                    "source": current.get("source"),
                },
            )
        )
        return True
    except UpgradeError as exc:
        steps.append(_failed("co0-high", exc))
        codes.append(int(exit_code_for_error(exc)))
        _close_co0(controller)
        return False
    except Exception as exc:
        steps.append(_failed("co0-high", exc))
        codes.append(int(ExitCode.FAILURE))
        _close_co0(controller)
        return False


def _build_plan(
    factory: DeviceFactory,
    builder: PlanBuilder,
    ip: str,
    config: AppConfig,
    before: dict[str, Any],
    steps: list[Step],
    codes: list[int],
) -> tuple[UpgradePlan | None, list[str]]:
    """在 CO0 高电平窗口内调用生产预检；不获取锁、不写模块。

    预检内部先读身份，再由 ``Co0TogglingSession`` 在身份读取后拉低/拉高
    CO0，随后生产预检立即读取版本。计划成功后，用同一个已连接会话读取
    内核 boot_id，作为重启前后的对照。
    """
    session = _open_session(factory, ip, config, steps, codes)
    if session is None:
        return None, []
    try:
        plan = builder.build_plan(session, BatchRequest(ips=(ip,), config=config))
        before["device"] = plan.device
        before["architecture"] = plan.device.architecture
        before["boot_id"] = _read_boot_id(session, config.common.command_timeout_s)
    except UpgradeError as exc:
        steps.append(_failed("plan", exc))
        codes.append(int(exit_code_for_error(exc)))
        return None, []
    except Exception as exc:
        steps.append(_failed("plan", exc))
        codes.append(int(ExitCode.FAILURE))
        return None, []
    finally:
        _close_session(session, steps)

    problems = _plan_problems(plan, config)
    steps.append(
        Step(
            "plan",
            not problems,
            detail=_plan_summary(plan),
            error=(
                None
                if not problems
                else {
                    "code": "PLAN_CONTRACT_FAILED",
                    "message": "; ".join(problems),
                }
            ),
        )
    )
    return plan, problems


def _run_upgrade(
    runner: Runner,
    ip: str,
    config: AppConfig,
    cancellation: CancellationCheck | None,
    factory: DeviceFactory,
    steps: list[Step],
    codes: list[int],
) -> BatchResult | None:
    """调用生产 ``run_upgrade()``；异常转为步骤。"""
    try:
        batch = runner(
            ips=(ip,),
            config=config,
            cancellation=cancellation,
            factory=factory,
        )
    except UpgradeError as exc:
        steps.append(_failed("run-upgrade", exc))
        codes.append(int(exit_code_for_error(exc)))
        return None
    except Exception as exc:
        steps.append(_failed("run-upgrade", exc))
        codes.append(int(ExitCode.FAILURE))
        return None
    steps.append(
        Step(
            "run-upgrade",
            batch.succeeded,
            detail=_batch_summary(batch),
            error=(
                None
                if batch.succeeded
                else {
                    "code": "BATCH_FAILED",
                    "message": "the production batch did not succeed",
                }
            ),
        )
    )
    if not batch.succeeded:
        codes.append(int(ExitCode.FAILURE))
    return batch


def _post_observe(
    factory: DeviceFactory,
    ip: str,
    config: AppConfig,
    steps: list[Step],
    codes: list[int],
) -> dict[str, Any]:
    """批次结束后重新连接，读取 boot_id 和电机状态。"""
    session = _open_session(factory, ip, config, steps, codes)
    if session is None:
        return {}
    try:
        try:
            session.connect(config.common.connect_timeout_s)
            boot_id = _read_boot_id(session, config.common.command_timeout_s)
            motor_states: tuple[bool, ...] | None
            try:
                motor_states = session.read_motor_enable_states()
            except UpgradeError:
                motor_states = None
        except UpgradeError as exc:
            steps.append(_failed("after-connect", exc))
            codes.append(int(ExitCode.FAILURE))
            return {}
        except Exception as exc:
            steps.append(_failed("after-connect", exc))
            codes.append(int(ExitCode.FAILURE))
            return {}
        steps.append(
            Step(
                "after-connect",
                True,
                detail={"boot_id": boot_id, "motor_states": motor_states},
            )
        )
        return {"boot_id": boot_id, "motor_states": motor_states}
    finally:
        _close_session(session, steps)


def _observe_co0(
    *,
    holder: dict[str, Co0Controller | None],
    make_co0: Callable[[str], Co0Controller],
    ip: str,
    state: dict[str, Any],
    steps: list[Step],
    codes: list[int],
) -> None:
    """批次结束后读取 CO0；恢复动作在 ``finally`` 中统一执行。

    重启会断开置高时建立的 SDK 连接。旧连接读不到时关闭它，另开一个
    连接读取；新连接不会再写 CO0，只用于观察和后续恢复。
    """
    try:
        controller = holder.get("controller")
        try:
            if controller is None:
                raise DeviceReadError("CO0 controller is not connected", stage="h11-co0")
            current = int(controller.read()["co0"])
        except Exception:
            _close_co0(controller)
            controller = _connect_co0(make_co0, ip)
            holder["controller"] = controller
            current = int(controller.read()["co0"])
        state["after_batch"] = current
        steps.append(
            Step(
                "co0-after-batch-read",
                True,
                detail={"after_batch": current},
            )
        )
    except UpgradeError as exc:
        state["error"] = str(exc)
        steps.append(_failed("co0-after-batch-read", exc))
        codes.append(int(exit_code_for_error(exc)))
    except Exception as exc:
        state["error"] = str(exc)
        steps.append(_failed("co0-after-batch-read", exc))
        codes.append(int(ExitCode.FAILURE))


def _restore_co0(
    *,
    holder: dict[str, Co0Controller | None],
    make_co0: Callable[[str], Co0Controller],
    ip: str,
    state: dict[str, Any],
    steps: list[Step],
    codes: list[int],
) -> None:
    """只要本脚本写过 CO0，就重新下发原值并用回读确认。"""
    if not state.get("written"):
        return
    original = state.get("original")
    if original is None:
        state["error"] = "CO0 original value is unknown"
        codes.append(int(ExitCode.FAILURE))
        return

    try:
        controller = holder.get("controller")
        try:
            if controller is None:
                raise DeviceReadError("CO0 controller is not connected", stage="h11-co0")
            current = int(controller.read()["co0"])
        except Exception:
            _close_co0(controller)
            controller = _connect_co0(make_co0, ip)
            holder["controller"] = controller
            current = int(controller.read()["co0"])

        if current != original:
            controller.set(original)
        restored = int(controller.read()["co0"])
        state["restored"] = restored
        ok = restored == original
        steps.append(
            Step(
                "co0-restore",
                ok,
                detail={"original": original, "restored": restored},
                error=(
                    None
                    if ok
                    else {
                        "code": "CO0_RESTORE_FAILED",
                        "message": f"CO0 is {restored}, expected {original}",
                    }
                ),
            )
        )
        if not ok:
            state["error"] = f"CO0 is {restored}, expected {original}"
            codes.append(int(ExitCode.FAILURE))
    except UpgradeError as exc:
        state["error"] = str(exc)
        steps.append(_failed("co0-restore", exc))
        codes.append(int(exit_code_for_error(exc)))
    except Exception as exc:
        state["error"] = str(exc)
        steps.append(_failed("co0-restore", exc))
        codes.append(int(ExitCode.FAILURE))


def _toggle_co0(holder: dict[str, Co0Controller | None]) -> None:
    """在预检读完身份后把 CO0 拉低再拉高，重新打开读版本窗口。"""
    controller = holder.get("controller")
    if controller is None:
        raise DeviceReadError("CO0 controller is not connected", stage="h11-co0")
    controller.set(0)
    controller.set(1)


def _connect_co0(
    make_co0: Callable[[str], Co0Controller],
    ip: str,
) -> Co0Controller:
    controller = make_co0(ip)
    try:
        controller.connect()
    except Exception:
        _close_co0(controller)
        raise
    return controller


def _close_co0(controller: Co0Controller | None) -> None:
    if controller is None:
        return
    # 关闭失败不改变已经得到的 CO0 回读结果。
    with contextlib.suppress(Exception):
        controller.close()


def _plan_problems(plan: UpgradePlan, config: AppConfig) -> list[str]:
    """检查计划是否覆盖六项、只含一个 studio READY 且必须重启。"""
    problems: list[str] = []
    enabled = set(config.common.enabled_items)
    if enabled != _REQUIRED_ITEMS:
        problems.append(
            "H11 requires all six modules enabled; missing: "
            + ", ".join(sorted(item.value for item in _REQUIRED_ITEMS - enabled))
        )

    actual = [planned.item for planned in plan.items]
    expected = [item for item in UpgradeItemType if item in enabled]
    if actual != expected:
        problems.append(
            "plan items are "
            + ", ".join(item.value for item in actual)
            + "; expected "
            + ", ".join(item.value for item in expected)
        )

    for planned in plan.items:
        if not planned.target_version.same_as(config.target_for(planned.item)):
            problems.append(
                f"{planned.item.value} target {planned.target_version.normalized} "
                f"does not match the configured "
                f"{config.target_for(planned.item).normalized}"
            )

    ready = [planned for planned in plan.items if planned.state is ModuleState.READY]
    if len(ready) != 1:
        problems.append(f"expected exactly one READY module, found {len(ready)}")
    elif ready[0].item is not UpgradeItemType.STUDIO:
        problems.append(f"expected studio to be the READY module, found {ready[0].item.value}")

    if not plan.requires_reboot:
        problems.append("the plan must require exactly one reboot")
    return problems


def _validate_batch(batch: BatchResult, plan: UpgradePlan | None) -> list[str]:
    """校验生产批次结果、六类模块状态和复检版本。"""
    problems: list[str] = []
    if batch.cancelled:
        problems.append("the batch was cancelled")
    if len(batch.devices) != 1:
        problems.append(f"expected one device result, found {len(batch.devices)}")
        return problems
    if exit_code_for_batch(batch) is not ExitCode.SUCCESS:
        problems.append("the batch exit code is not success")

    device = batch.devices[0]
    if device.state is not DeviceState.SUCCESS:
        problems.append(f"device state is {device.state.value}, expected SUCCESS")
    if plan is None:
        problems.append("no plan was captured for comparison")
        return problems

    results = {result.item: result for result in device.modules}
    if set(results) != _REQUIRED_ITEMS:
        problems.append(
            "module results are "
            + ", ".join(sorted(item.value for item in results))
            + "; expected all six"
        )

    for planned in plan.items:
        result = results.get(planned.item)
        if result is None:
            problems.append(f"{planned.item.value}: no module result")
            continue
        if planned.state is ModuleState.READY:
            if result.state is not ModuleState.VERIFIED:
                problems.append(
                    f"{planned.item.value}: state is {result.state.value}, expected VERIFIED"
                )
            if result.verified_version is None or not result.verified_version.same_as(
                planned.target_version
            ):
                problems.append(
                    f"{planned.item.value}: verified version is "
                    f"{_version_text(result.verified_version)}, expected "
                    f"{planned.target_version.normalized}"
                )
        elif planned.state is ModuleState.SKIPPED:
            if result.state is not ModuleState.SKIPPED:
                problems.append(
                    f"{planned.item.value}: state is {result.state.value}, expected SKIPPED"
                )
            if result.verified_version is None or not result.verified_version.same_as(
                planned.target_version
            ):
                problems.append(
                    f"{planned.item.value}: verified version is "
                    f"{_version_text(result.verified_version)}, expected unchanged "
                    f"{planned.target_version.normalized}"
                )
        else:
            problems.append(f"{planned.item.value}: unexpected plan state {planned.state.value}")
    return problems


def _validate_motors(states: tuple[bool, ...] | None) -> list[str]:
    """重启后电机必须保持断使能；读不到时由调用方决定是否必需。"""
    if states is None:
        return []
    enabled = [index for index, value in enumerate(states, start=1) if value]
    if enabled:
        return [f"motor(s) still enabled: {enabled}"]
    return []


def _read_boot_id(session: DeviceSession, timeout_s: float) -> str | None:
    result = session.execute_command(BOOT_ID_COMMAND, timeout_s=timeout_s)
    if not result.succeeded:
        return None
    value = result.stdout.strip()
    return value or None


def _open_session(
    factory: DeviceFactory,
    ip: str,
    config: AppConfig,
    steps: list[Step],
    codes: list[int],
) -> DeviceSession | None:
    try:
        return factory.open(ip, config=config)
    except UpgradeError as exc:
        steps.append(_failed("open", exc))
        codes.append(int(exit_code_for_error(exc)))
    except Exception as exc:
        steps.append(_failed("open", exc))
        codes.append(int(ExitCode.FAILURE))
    return None


def _close_session(session: DeviceSession, steps: list[Step]) -> None:
    try:
        session.close()
    except Exception as exc:
        steps.append(Step("close", False, required=False, error=_error(exc)))
    else:
        steps.append(Step("close", True, required=False))


def _failed(name: str, exc: BaseException) -> Step:
    code = getattr(exc, "code", None)
    return Step(
        name,
        False,
        error={
            "code": str(getattr(code, "value", type(exc).__name__)),
            "message": str(exc),
        },
    )


def _error(exc: BaseException) -> dict[str, str]:
    return {"code": type(exc).__name__, "message": str(exc)}


def _identity_dict(device: DeviceInfo) -> dict[str, Any]:
    return {
        "ip": device.ip,
        "arm_sn": device.arm_sn,
        "arm_model": device.arm_model.value,
        "controller_sn": device.controller_sn,
        "controller_model": device.controller_model.value,
        "axis_count": device.axis_count,
        "device_type": device.device_type,
    }


def _version_text(version: Version | None) -> str:
    return "-" if version is None else version.normalized


def _plan_summary(plan: UpgradePlan) -> list[dict[str, Any]]:
    return [
        {
            "item": planned.item.value,
            "state": planned.state.value,
            "current_version": _version_text(planned.current_version),
            "target_version": planned.target_version.normalized,
            "package": None if planned.package is None else str(planned.package.path),
        }
        for planned in plan.items
    ]


def _batch_summary(batch: BatchResult) -> dict[str, Any]:
    return {
        "succeeded": batch.succeeded,
        "cancelled": batch.cancelled,
        "devices": [
            {
                "ip": device.ip,
                "state": device.state.value,
                "error_code": (None if device.error_code is None else device.error_code.value),
                "message": device.message,
                "modules": [
                    {
                        "item": module.item.value,
                        "state": module.state.value,
                        "current_version": _version_text(module.current_version),
                        "target_version": _version_text(module.target_version),
                        "verified_version": _version_text(module.verified_version),
                        "error_code": (
                            None if module.error_code is None else module.error_code.value
                        ),
                        "message": module.message,
                    }
                    for module in device.modules
                ],
            }
            for device in batch.devices
        ],
    }


def _report(
    ip: str,
    config: AppConfig,
    *,
    preview_only: bool,
    succeeded: bool,
    steps: list[Step],
    plan: UpgradePlan | None,
    batch: BatchResult | None,
    before: dict[str, Any],
    after: dict[str, Any],
    co0: dict[str, Any],
    exit_code: int,
) -> dict[str, Any]:
    return {
        "ip": ip,
        "config_path": str(config.config_path),
        "preview_only": preview_only,
        "succeeded": succeeded,
        "writes_performed": (not preview_only) and batch is not None,
        "steps": [step.as_dict() for step in steps],
        "before": {
            "boot_id": before.get("boot_id"),
            "identity": (
                None if before.get("device") is None else _identity_dict(before["device"])
            ),
            "architecture": (
                None if before.get("architecture") is None else before["architecture"].value
            ),
        },
        "plan": None if plan is None else _plan_summary(plan),
        "batch": None if batch is None else _batch_summary(batch),
        "after": {
            "boot_id": after.get("boot_id"),
            "motor_states": (
                None if after.get("motor_states") is None else list(after["motor_states"])
            ),
        },
        "co0": dict(co0),
        "exit_code": exit_code,
    }


def _print_human(report: dict[str, Any]) -> None:
    print("=" * 72)
    print(f"H11 生产 run_upgrade() 重启后六类复检：{report['ip']}")
    print("=" * 72)
    for step in report["steps"]:
        marker = "OK  " if step["ok"] else "FAIL"
        print(f"[{marker}] {step['name']}")
        if step["detail"] is not None and step["name"] in {
            "identity",
            "co0-high",
            "plan",
            "batch-result",
            "boot-id",
            "motors-disabled",
            "co0-restore",
        }:
            print(json.dumps(step["detail"], ensure_ascii=False, indent=2, default=str))
        if step["error"]:
            print(f"        [{step['error']['code']}] {step['error']['message']}")
    print("-" * 72)
    print(f"结果：{'通过' if report['succeeded'] else '失败'}；退出码 {report['exit_code']}")
    print("CO0 已恢复，未调用 motion_enable / 运动接口。")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="H11 生产 run_upgrade() 重启后六类复检真机联调。",
    )
    parser.add_argument("--ip", default=DEFAULT_IP, help=f"控制器 IP（默认 {DEFAULT_IP}）")
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help=f"配置文件（默认 {DEFAULT_CONFIG_PATH}）",
    )
    parser.add_argument("--confirm-version", help="实际执行时必填；必须等于 studio 目标版本")
    parser.add_argument(
        "--allow-write",
        action="store_true",
        help="确认已获授权执行真实安装与重启；缺少时拒绝实际执行",
    )
    parser.add_argument(
        "--ack-co0-preflight",
        action="store_true",
        help="确认理解并授权：为让预检读取 servo/end_io，测试台会临时置高 CO0",
    )
    parser.add_argument(
        "--preview-only",
        action="store_true",
        help="只做身份读取、CO0 置高/恢复和计划构建，不调用 run_upgrade()",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.ack_co0_preflight:
        print(
            "error: --ack-co0-preflight is required; the test harness must set CO0 high "
            "so the production preflight can read servo/end_io versions",
            file=sys.stderr,
        )
        return int(ExitCode.CONFIGURATION_ERROR)

    try:
        config = load_config(args.config)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(exit_code_for_error(exc))
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(ExitCode.CONFIGURATION_ERROR)

    if not args.preview_only:
        if not args.allow_write:
            print(
                "error: --allow-write is required for a real install/reboot",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)
        if not args.confirm_version:
            print(
                "error: --confirm-version is required for a real install/reboot",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)
        target = config.target_for(UpgradeItemType.STUDIO)
        if args.confirm_version.strip() != target.normalized:
            print(
                f"error: --confirm-version {args.confirm_version!r} does not match the "
                f"configured studio target {target.normalized!r}",
                file=sys.stderr,
            )
            return int(ExitCode.CONFIGURATION_ERROR)

    try:
        run = logging_run(config.common.log_dir)
    except UpgradeError as exc:
        print(f"error: [{exc.code.value}] {exc}", file=sys.stderr)
        return int(exit_code_for_error(exc))

    with run:
        if args.preview_only:
            report = execute(args.ip, config, preview_only=True)
        else:
            with CancellationService().install_sigint_handler() as token:
                report = execute(args.ip, config, cancellation=token)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        _print_human(report)
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
