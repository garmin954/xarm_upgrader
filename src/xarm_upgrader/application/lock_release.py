"""把重启前释放设备锁失败的记录转成统一警告。"""

from __future__ import annotations


def lock_release_error(session: object) -> BaseException | None:
    """读取会话记录的重启前放锁异常；未记录或类型不符时返回 ``None``。"""
    error = getattr(session, "lock_release_error", None)
    return error if isinstance(error, BaseException) else None


def lock_release_warning(error: BaseException) -> str:
    """生成可读警告：释放失败意味着锁可能仍留在设备上，需要人工处理。"""
    detail = str(error).strip() or type(error).__name__
    return (
        f"releasing the device lock before reboot failed: {detail}; "
        "the lock may still be present on the device and must be checked "
        "and removed manually"
    )
