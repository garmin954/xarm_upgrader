"""xArm 控制器身份读取与校验（机械臂 XF/XI/XS + DG1000 控制器）。

用 SDK 只读适配器的结果组装 ``DeviceInfo``，再套用
``domain/policies/identity.py`` 的规则：机械臂 SN 仅解析机型与代际，
轴数直接采用 SDK ``xarm.axis``；控制盒 SN 必须为 14 位 ASCII 字母数字且
前六位为 ``DG1000``。只读：不使能、不运动、不写参数、不调用 ``clean_error()``。
"""

from __future__ import annotations

from xarm_upgrader.devices.sdk.adapter import XArmSdkAdapter
from xarm_upgrader.domain.enums.device import Architecture, ControllerModel
from xarm_upgrader.domain.exceptions import DeviceIdentityError
from xarm_upgrader.domain.models.device import DeviceInfo
from xarm_upgrader.domain.policies.identity import (
    arm_model_from_sn,
    controller_model_from_sn,
    is_lite6_controller,
    validate_arm_sn,
    validate_controller_sn,
    validate_device_identity,
)


def read_controller_identity(
    adapter: XArmSdkAdapter,
    *,
    ip: str,
    architecture: Architecture,
) -> DeviceInfo:
    """从 SDK 读取身份字段并组装、校验 ``DeviceInfo``。

    ``architecture`` 必须由 SSH ``uname -m`` 等独立来源确认后传入；
    本函数不推断架构。任何一项校验失败都抛 ``DeviceIdentityError``，
    调用方不得继续写操作。
    """
    arm_sn = adapter.read_arm_sn()
    controller_sn = adapter.read_control_box_sn()
    sdk_axis = adapter.read_axis_count()
    device_type = adapter.read_device_type()

    validate_arm_sn(arm_sn)
    validate_controller_sn(controller_sn)
    if not is_lite6_controller(controller_sn):
        raise DeviceIdentityError(
            "controller SN does not identify a supported DG1000 controller",
            stage="identity",
        )

    device = DeviceInfo(
        ip=ip,
        arm_sn=arm_sn,
        arm_model=arm_model_from_sn(arm_sn),
        controller_sn=controller_sn,
        controller_model=controller_model_from_sn(controller_sn),
        architecture=architecture,
        axis_count=sdk_axis,
        device_type=device_type,
    )
    return validate_device_identity(device)


__all__ = [
    "Architecture",
    "ControllerModel",
    "arm_model_from_sn",
    "controller_model_from_sn",
    "is_lite6_controller",
    "read_controller_identity",
    "validate_arm_sn",
    "validate_controller_sn",
    "validate_device_identity",
]
