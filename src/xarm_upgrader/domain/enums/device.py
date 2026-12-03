"""Device and controller classification values."""

from __future__ import annotations

from enum import Enum


class ArmModel(str, Enum):
    """Arm family names recognised by the requirements.

    The SN second-character axis mapping (F=5, I=6, S=7) is confirmed by the
    xArm SDK source, but XS1305 hardware validation is still pending. Do not
    treat model recognition as verified hardware support.
    """

    XF1305 = "XF1305"
    XI1305 = "XI1305"
    XS1305 = "XS1305"


class ControllerModel(str, Enum):
    """Supported controller families."""

    DG1000 = "DG1000"


class Architecture(str, Enum):
    """Controller architecture; values match the package filename tokens."""

    AARCH64 = "aarch64"
    X86_64 = "x86_64"
