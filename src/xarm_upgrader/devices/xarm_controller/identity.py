"""xArm 控制器身份读取与校验（机械臂 XF/XI/XS + DG1000 控制器）。

本模块把 SDK 只读适配器的结果组装成 ``DeviceInfo``，再应用
``domain/policies/identity.py`` 中的纯规则：

* 机械臂 SN → 机型（XF1305/XI1305/XS1305）与期望轴数；
* 运行时轴数以 SDK ``xarm.axis`` 为准，与 SN 映射交叉校验；
* 控制盒 SN 按 ``DG``/``DL`` + ``100`` 判定为 Lite6 系列（含 DG1000）。

只读：不使能、不运动、不写参数、不调用 ``clean_error()``。
"""

from __future__ import annotations

from xarm_upgrader.devices.sdk.adapter import XArmSdkAdapter
from xarm_upgrader.domain.enums.device import Architecture, ControllerModel
from xarm_upgrader.domain.exceptions import DeviceIdentityError
from xarm_upgrader.domain.models.device import DeviceInfo
from xarm_upgrader.domain.policies.identity import (
    arm_model_from_sn,
    axis_count_from_sn,
    controller_model_from_sn,
    cross_check_axis_count,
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
            "controller SN does not identify a Lite6/DG1000 controller",
            stage="identity",
        )
    # 运行时轴数以 SDK 为准，SN 只作交叉校验
    cross_check_axis_count(arm_sn, sdk_axis)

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


def expected_axis_count(arm_sn: str) -> int:
    """返回 SN 对应的期望轴数，供预检与日志使用。"""
    return axis_count_from_sn(arm_sn)


__all__ = [
    "Architecture",
    "ControllerModel",
    "arm_model_from_sn",
    "controller_model_from_sn",
    "cross_check_axis_count",
    "expected_axis_count",
    "is_lite6_controller",
    "read_controller_identity",
    "validate_arm_sn",
    "validate_controller_sn",
    "validate_device_identity",
]
