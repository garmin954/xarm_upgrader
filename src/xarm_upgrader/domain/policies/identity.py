"""设备身份校验规则，来自已验证的旧工具行为与 SDK 源码。

轴数映射由 xArm SDK 源码确认（``xarm/x3/xarm.py``：
``axis_map = {5: 'F', 6: 'I', 7: 'S'}``，且要求 ``sn[0] == 'X'``、
``sn[1] == axis_map[axis]``）。旧工具额外的 ``sn[1] == 'X' -> 6`` 分支
SDK 不支持，本模块不移植。

本模块只放纯规则，不做 I/O；运行时轴数以 SDK ``xarm.axis`` 为准，
SN 映射只用于交叉校验，不一致即阻断。
"""

from __future__ import annotations

import re

from xarm_upgrader.domain.enums.device import ArmModel, ControllerModel
from xarm_upgrader.domain.exceptions import DeviceIdentityError
from xarm_upgrader.domain.models.device import DeviceInfo

_ARM_SN_PATTERN = re.compile(r"[A-Za-z0-9]{14}")
_BLOCKED_CONTROLLER_SNS = frozenset({"", "XX0000"})
_CONTROLLER_PREFIXES = frozenset({"DL", "DG"})
_CONTROLLER_FAMILY = "100"

#: SN 第 2 个字符 → 轴数，来自 SDK ``axis_map``。
AXIS_COUNT_BY_SN_CHAR: dict[str, int] = {"F": 5, "I": 6, "S": 7}

#: 初版只支持 1305 代际；其它代际必须显式拒绝，不得默认兼容。
SUPPORTED_ARM_GENERATION = "1305"

RECOGNIZED_ARM_MODELS: frozenset[ArmModel] = frozenset(
    {ArmModel.XF1305, ArmModel.XI1305, ArmModel.XS1305}
)


def validate_arm_sn(arm_sn: str) -> str:
    """校验机械臂 SN 为 14 位 ASCII 字母数字。"""
    if _ARM_SN_PATTERN.fullmatch(arm_sn) is None:
        raise DeviceIdentityError(
            "arm SN must be 14 ASCII alphanumeric characters",
            stage="identity",
        )
    return arm_sn


def arm_model_from_sn(arm_sn: str) -> ArmModel:
    """从机械臂 SN 解析机型。

    规则：``sn[0] == 'X'``，``sn[1]`` ∈ {F, I, S}，``sn[2:6]`` 为代际。
    仅接受初版范围内的 1305 代际，其余代际或前缀直接阻断。
    """
    validate_arm_sn(arm_sn)
    sn = arm_sn.upper()
    if sn[0] != "X":
        raise DeviceIdentityError(
            f"arm SN must start with 'X' for a standard xArm: {arm_sn!r}",
            stage="identity",
        )
    if sn[1] not in AXIS_COUNT_BY_SN_CHAR:
        raise DeviceIdentityError(
            f"arm SN second character {sn[1]!r} is not one of F/I/S: {arm_sn!r}",
            stage="identity",
        )
    generation = sn[2:6]
    if generation != SUPPORTED_ARM_GENERATION:
        raise DeviceIdentityError(
            f"arm generation {generation!r} is outside the supported scope "
            f"({SUPPORTED_ARM_GENERATION})",
            stage="identity",
        )
    return ArmModel(f"X{sn[1]}{generation}")


def axis_count_from_sn(arm_sn: str) -> int:
    """按 SDK 映射从 SN 推导轴数：F=5、I=6、S=7。"""
    model = arm_model_from_sn(arm_sn)
    return AXIS_COUNT_BY_SN_CHAR[model.value[1]]


def cross_check_axis_count(arm_sn: str, sdk_axis: int) -> int:
    """用 SDK 轴数校验 SN 映射。

    运行时以 SDK 为准；两者不一致说明 SN 与设备不符，必须阻断，不能
    任选其一继续。
    """
    expected = axis_count_from_sn(arm_sn)
    if sdk_axis != expected:
        raise DeviceIdentityError(
            f"SDK axis {sdk_axis} does not match SN-derived axis {expected}",
            stage="identity",
        )
    return sdk_axis


def validate_controller_sn(controller_sn: str) -> str:
    """拒绝空值和占位控制盒 SN。"""
    if controller_sn in _BLOCKED_CONTROLLER_SNS:
        raise DeviceIdentityError(
            "controller SN is empty or a placeholder",
            stage="identity",
        )
    return controller_sn


def is_lite6_controller(controller_sn: str) -> bool:
    """按旧工具规则判断 Lite6 系列控制器（含 DG1000）。

    规则：前两位为 ``DG`` 或 ``DL``，且第 3-5 位为 ``100``。
    与旧工具一致，本函数只检查前 5 个字符，不强制 SN 总长度；
    需要更长 SN 的解析步骤必须自行校验长度。SN 为空时返回 ``False``。
    """
    if not isinstance(controller_sn, str) or len(controller_sn) < 5:
        return False
    return controller_sn[:2] in _CONTROLLER_PREFIXES and controller_sn[2:5] == _CONTROLLER_FAMILY


def controller_model_from_sn(controller_sn: str) -> ControllerModel:
    """按已验证前缀规则判定控制器型号。"""
    validate_controller_sn(controller_sn)
    if not is_lite6_controller(controller_sn):
        raise DeviceIdentityError(
            "controller SN does not identify a supported DG1000 controller",
            stage="identity",
        )
    return ControllerModel.DG1000


def ensure_recognized_arm_model(arm_model: ArmModel) -> ArmModel:
    """拒绝需求范围外的机型。"""
    if arm_model not in RECOGNIZED_ARM_MODELS:
        raise DeviceIdentityError(
            f"unsupported arm model: {arm_model!r}",
            stage="identity",
        )
    return arm_model


#: 2026-12-10 客户确认的正式支持组合：XF1305 / XI1305 / XS1305 + DG1000。
#: 三者同属 1305 代际，仅轴数不同（F=5、I=6、S=7）；更早代际在身份阶段拒绝。
SUPPORTED_UPGRADE_ARM_MODELS: frozenset[ArmModel] = frozenset(
    {ArmModel.XF1305, ArmModel.XI1305, ArmModel.XS1305}
)
SUPPORTED_UPGRADE_CONTROLLER_MODEL = ControllerModel.DG1000


def ensure_upgrade_supported(
    device: DeviceInfo,
    *,
    allowed_arm_models: frozenset[ArmModel] = frozenset(),
) -> DeviceInfo:
    """只有 1305 代际的 XF/XI/XS + DG1000 允许进入升级流程。

    识别阶段与写操作门禁使用同一组 1305 机型；更早代际（XS1303、UF850 等）
    在身份阶段已被代际规则拒绝。

    ``allowed_arm_models`` 保留为**未来机型**的显式例外：它只放宽机型这一项，
    不跳过 SN、轴数交叉校验、控制器型号、架构或后续版本/包校验。当前三种
    正式支持机型不会用到它。
    """
    permitted = SUPPORTED_UPGRADE_ARM_MODELS | allowed_arm_models
    if device.arm_model not in permitted:
        if allowed_arm_models:
            allowed_text = ", ".join(sorted(model.value for model in permitted))
            raise DeviceIdentityError(
                f"arm model {device.arm_model.value} is not supported for upgrade; "
                f"allowed by this configuration: {allowed_text}; official models: "
                "XF1305/XI1305/XS1305",
                stage="identity",
            )
        raise DeviceIdentityError(
            f"arm model {device.arm_model.value} is not supported for upgrade; "
            "only XF1305/XI1305/XS1305 are allowed",
            stage="identity",
        )
    if device.controller_model is not SUPPORTED_UPGRADE_CONTROLLER_MODEL:
        raise DeviceIdentityError(
            f"controller model {device.controller_model.value} is not supported "
            "for upgrade; only DG1000 is allowed",
            stage="identity",
        )
    return device


def validate_device_identity(device: DeviceInfo) -> DeviceInfo:
    """对设备快照应用全部本地可验证的身份检查。"""
    validate_arm_sn(device.arm_sn)
    ensure_recognized_arm_model(device.arm_model)
    cross_check_axis_count(device.arm_sn, device.axis_count)
    validate_controller_sn(device.controller_sn)
    if device.controller_model is not ControllerModel.DG1000:
        raise DeviceIdentityError(
            f"unsupported controller model: {device.controller_model!r}",
            stage="identity",
        )
    if not is_lite6_controller(device.controller_sn):
        raise DeviceIdentityError(
            "controller SN does not identify a DG1000 controller",
            stage="identity",
        )
    return device
