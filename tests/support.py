"""Shared literals for tests."""

BASE_CONFIG = """\
[common]
ip_file = ips.txt
items = firmware,studio,servo,end_io,safe,pwr
reboot_wait_s = 180
connect_timeout_s = 10
command_timeout_s = 60
retry = 1
flash_retry = 0
log_dir = log

[Paths]
package_root = packages
flash_tool_dir = tools

[Versions]
firmware_xarm = 2.8.2
studio_xarm = 2.8.2
servo_1305 = 5.0.19
end_io_1305 = 3.1.7
safe_mini = 5.6.15
pwr_mini = 5.6.11
"""

PACKAGE_FILES = (
    "packages/firmware/xarmcontroller-aarch64-2.8.2.tar.gz",
    "packages/studio/xarmstudio-aarch64-2.8.2.tar.gz",
    "packages/driver/servo/xarm1305/ServoGD32F425App_V5.0.19_debug_20261103.bin",
    "packages/driver/end_io/xarm1350/xArmEndIOApp_V3.1.7_debug_20260811.bin",
    "packages/driver/safe/mini_controller/xArmSafeApp_V5.6.15_debug_20260506.bin",
    "packages/driver/power/mini_controller/xArmPwrApp_V5.6.11_debug_20250703.bin",
    "tools/arm_tool.tar.gz",
)
