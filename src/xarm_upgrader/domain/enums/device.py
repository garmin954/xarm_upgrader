"""设备与控制器分类取值。"""

from __future__ import annotations

from enum import Enum


class ArmModel(str, Enum):
    """已识别、正式支持的机械臂机型。

    XF1305（5 轴）、XI1305（6 轴）、XS1305（7 轴）均与 DG1000 控制器配套支持；
    SN 第 2 个字符映射轴数：F=5、I=6、S=7。
    """

    XF1305 = "XF1305"
    XI1305 = "XI1305"
    XS1305 = "XS1305"


class ControllerModel(str, Enum):
    """支持的控制器系列。"""

    DG1000 = "DG1000"


class Architecture(str, Enum):
    """控制器架构；取值与包文件名中的标记一致。"""

    AARCH64 = "aarch64"
    X86_64 = "x86_64"
