"""Boot ID 判定策略的单元测试。"""

from __future__ import annotations

import pytest

from xarm_upgrader.domain.exceptions import VersionPolicyError
from xarm_upgrader.domain.models.version import Version
from xarm_upgrader.domain.policies.boot import (
    END_IO_BOOT_ID_LEGACY,
    END_IO_BOOT_ID_NEW,
    end_io_boot_id,
)


@pytest.mark.parametrize("raw", ["1.0.0", "1.2.0", "1.99.99"])
def test_legacy_major_maps_to_boot_id_1(raw: str) -> None:
    """1.x 末端板使用 Boot ID 1。"""
    assert end_io_boot_id(Version.parse(raw)) == END_IO_BOOT_ID_LEGACY


@pytest.mark.parametrize("raw", ["2.0.0", "2.6.0", "3.1.0", "3.1.7"])
def test_new_major_maps_to_boot_id_9(raw: str) -> None:
    """2.x / 3.x 末端板使用 Boot ID 9。"""
    assert end_io_boot_id(Version.parse(raw)) == END_IO_BOOT_ID_NEW


def test_absent_version_is_rejected() -> None:
    """SDK 的 ``*.*.*`` 必须阻断，不得落到任何默认 Boot ID。

    旧代码用首字符判断，``'*'`` 不是 ``'1'``，会被误判为新版（ID 9）。
    """
    with pytest.raises(VersionPolicyError, match="not parseable"):
        end_io_boot_id(Version.absent())


def test_two_digit_major_is_not_treated_as_legacy() -> None:
    """``10.x`` 首字符是 ``1``，旧代码会误判为 1.x；这里按 major 阻断。"""
    with pytest.raises(VersionPolicyError, match="unsupported major"):
        end_io_boot_id(Version.parse("10.0.0"))


def test_zero_major_is_rejected() -> None:
    with pytest.raises(VersionPolicyError, match="unsupported major"):
        end_io_boot_id(Version.parse("0.9.9"))


def test_empty_version_is_rejected() -> None:
    with pytest.raises(VersionPolicyError):
        end_io_boot_id(Version.try_parse(""))
