# TASKS.md — AI Agent 分阶段开发任务

## Phase 0：资料确认（不得跳过）

已由 `xarm_new_product_tool` 代码和 `tools/arm_tool.tar.gz` 静态阅读核实的事实见 `REUSE_MAP.md`、`MODULES.md §6` 与 `docs/protocol-confirmation.md`。剩余：

- [x] **获取 `arm_tool.tar.gz`并通读 `flash.py`**：串口节点、`amba-pl011` 驱动切换命令、Boot ID 规则、YMODEM 参数、`ALL_SUCCEED_FLAG` 输出条件。记录见 `docs/protocol-confirmation.md`。
- [x] **从 `xarm_new_product_tool` 复核新增阻塞项**：`.ko` 部署、失败恢复、串口/命令超时、`io_version`、板号 8、tar 哈希、跳过/重试。结论见 `docs/protocol-confirmation.md §8.1`。
- [x] **确认 DG1000 镜像预置 `.ko`**：实机只读确认 `/lib/modules/5.10.110-rt65-v8-v1.0.2+/kernel/drivers/tty/serial/amba-pl011_official.ko` 存在，44,000 bytes，SHA256 `dad86ba2b8010f505abcbeddf3eef393605ddf45cc6a855db6dc29e3db46b5f4`，`vermagic` 与 `uname -r` 完全一致。**归档内 `.ko` 为 `5.10.92-rt60-v8-v1.0.1+` 构建，SHA256 `841566a2...`，不可部署到该 DG1000。** 详见 `docs/protocol-confirmation.md §8.2`。
- [ ] 在维护窗口验证 `amba-pl011_official.ko` 可加载；当前只确认文件存在且 `vermagic` 匹配，**未执行** `rmmod`/`insmod`。加载会停止控制器服务，必须先在平台确认失败恢复流程。
  - 2026-12-02 静态复核 `xarm_new_product_tool`：生产客户端全文无 `rmmod`/`insmod`/`modprobe`/`pl011` 命令，只上传、解压并调用控制器端 `flash.py`；归档 `flash.py:104-127` 在烧写流程内联执行 kill → `rmmod amba-pl011` → `insmod` → `chmod`，`run_cmd()` 丢弃返回码，`finally` 只打印 `ALL_SUCCEED_FLAG`。**生产项目没有独立的“加载验证”步骤，也没有失败恢复实现。** 因此维护窗口验证必须由平台先给出恢复步骤，不能照搬生产流程。
  - **2026-12-02 决定：初版按生产工具逻辑执行，不把该验证设为初版门禁。** 不增加独立 `.ko` 加载验证或自动恢复；风险保留，待平台给出恢复流程后再补做。见 `DRIVER_FLASH.md §9.1`。
- [x] 确认烧写失败后的驱动/服务恢复流程；当前 `flash.py` 不恢复 `amba-pl011`，也不重启被 kill 的 `xArmX3-controler` / `UserProgramServer`。**2026-12-04 已确认**：失败即停、不烧剩余关节；操作员手动重启控制器，控制器启动会自动恢复关节驱动与服务；仍不行再硬重启，最后汇总失败板卡。生产项目复核结论（`rmmod`/`insmod` 返回码未检查、失败返回 `-10`、仅 `all_succeed` 时整机重启）不变，旧项目无自动恢复实现。
  - 2026-12-04 再次复核 `xarm_new_product_tool` 源码：`command/robot_test_cmd.py:894-926` 仅在 `all_succeed` 时 `reboot()`，失败返回 `-10`；`handlers/tools/firmware.py:944` 的烧写 wrapper 只重试/解析标记；`tools/arm_tool.tar.gz` 内 `flash.py:104-127` 执行 kill → `rmmod` → `insmod` → `chmod`，`flash.py:191-193` 的 `finally` 只输出 `ALL_SUCCEED_FLAG`，不恢复驱动或服务。结论不变：旧项目无失败恢复逻辑，H23 必须由平台提供书面步骤。
  - 2026-12-04 恢复流程确认：失败后**不继续烧剩余关节**；操作员先手动重启控制器（控制器启动自动恢复关节驱动与服务）；仍不行（Bootloader 挂死/关节通信不上）再硬重启。工具不自动复位、不自动重启，只记录失败并停止。已核实的复位原语 `b'M'`（921600）与软复位帧（2000000）仅作协议参考，见 `docs/DRIVER_FLASH.md §9.2`。H23 失败场景本身仍未真机触发。
  - **2026-12-02 决定：初版按生产工具逻辑处理失败 — 停止当前设备、不恢复驱动/服务、不自动重启、不重试；现场恢复由人工按平台确认的步骤执行或整机重启。** 平台恢复文档仍是待办，但不阻塞初版实现。见 `DRIVER_FLASH.md §9.1`。
- [x] **板号 8 范围确认**：现行生产工具已删除 `ft_bin_file` 参数和上传分支，`range(1, 8)` 只处理 1-7；板号 8 不在当前生产范围。若需求包含 FT，必须补 `ft_app.bin` 包规则、上传和验收；否则在新项目中明确标记不支持。
- [x] **`io_version` 风险复核**：SDK `get_tgpio_version()` 正常返回 `(code, "x.y.z")`，失败时通常为 `'*.*.*'` 而非空串；生产自动选包路径检查 `io_ret`/非空，但烧写调用忽略 `io_ret`。新项目必须对末端板校验 `ret == 0` 且版本可解析，不能用 `'*.*.*'` 猜 Boot ID。
- [x] **核对生产现场 `arm_tool.tar.gz` 与本仓库样本 SHA256**：已安装生产工具 `C:\Program Files\UFACTORY 生产工具\resources\tools\driver_update\arm_tool.tar.gz`、生产资源目录 `\\192.168.1.19\releases\QA_Data\resources\tools\driver_update\arm_tool.tar.gz`、生产 `resources.zip` 内同路径条目均为 28,230 bytes、SHA256 `4ff286cfb0a134a9018bed9cf2917accd4988a3110e29f1e5a9c7d9e74e709dc`，与本仓库 `tools/arm_tool.tar.gz` 一致。详见 `docs/protocol-confirmation.md §8.3`。控制器内已解压副本未直接读取。
- [x] **归档 `.ko` 兼容性确认**：归档内 `drivers/amba-pl011_official.ko` 的 `vermagic=5.10.92-rt60-v8-v1.0.1+`，与 DG1000 的 `5.10.110-rt65-v8-v1.0.2+` 不一致；不得复制到 DG1000。生产工具使用的是镜像预置模块。
- [x] 实机采样 DG1000 + XS1305：`xarm.version_number`、`get_servo_version(8)`、`get_tgpio_version()`、`arm.get_power_board_version()`、`xarm.sn`、`xarm.control_box_sn`、`xarm.axis`、`xarm.device_type`、`uname -m`、18330 探测结果，写入 `docs/protocol-confirmation.md`。
  - [x] 2026-12-02 部分采样（SDK 只读）：实机完整 SN `XS130308B22L06`（前缀 **XS1303，不是 XS1305**）；`version_number=(2,7,110)`、`axis=7`、`device_type=7`；急停 IO 触发（err=2），`get_servo_version(8)`/`get_tgpio_version()` 返回 code 10 `*.*.*`（无效）；电源/安全 `5.6.11`/`5.6.15`；18330 发送 `UFACTORY` 返回 128 bytes。详见 `protocol-confirmation.md §8.4`。
- [x] **确认 `XF/XI/XS1305` 轴数映射**：SDK `1.18.11` `xarm/x3/xarm.py:1840` 定义 `axis_map = {5:'F', 6:'I', 7:'S'}`，`:1844` 要求标准 xArm SN 满足 `sn[0]=='X' and sn[1]==axis_map[self.axis]`。结论：`XF1305`=5 轴、`XI1305`=6 轴、`XS1305`=7 轴；`1305` 是系列/代际代号，不是轴数。2026-12-02 XS1303 实机 `XS` 前缀 + `xarm.axis=7` 一致。运行时轴数仍以 SDK `xarm.axis` 为准，SN 映射只作交叉校验，不一致即阻断；旧代码的 `sn[1]=='X' → 6` 分支不移植。**12-02 时尚无 XS1305 采样；2026-12-04 已采样，见下。** 详见 `protocol-confirmation.md §8.5`。
  - 2026-12-04 XS1305 + DG1000 L0 只读联调通过（H1 新固件分支、H2、H3、H4、H5，含真实包 `build_plan`）；同日 192.168.1.51（UF850 + AC8500，非目标机型）验证 H1 老固件密码分支可连接，身份/版本按规则阻断。XS1305 SN `XS130510D43A04`、DG1000 SN `DG100022050L01`。**仍无任何写路径验证**，不得标记为完整支持。见 `docs/HARDWARE_TESTS.md §3.1–3.2`。
    - 2026-12-04 复采更正：`192.168.1.76` 现为 XS1305（SN `XS130510D43A04`）+ DG1000（SN `DG100022050L01`），固件 `2.8.2`，七轴，六类版本均已达目标；12-02 记录的 XS1303（SN `XS130308B22L06`）已不在该 IP。XS1303 本次未接入网络，其代际阻断由单元测试覆盖。
    - 2026-12-04 H6 设备锁真机通过：初始 ABSENT、acquire/release、`/tmp` 暂存清理、HELD/FOREIGN/STALE/UNREADABLE 全部按预期阻断且不自动删除残留。已固化为 `scripts/hardware_lock_smoke.py`（需 `--allow-lock-write`），并在 `192.168.1.76` 复跑通过。见 `docs/HARDWARE_TESTS.md §3.3`。
    - 2026-12-04 H7 固件降级 `2.8.2 → 2.7.1` 真机通过：安装脚本退出码 0、重启后 SDK 报告 `2.7.1`、boot_id 变化确认实际重启、人工使能后六类版本全部可读。期间修复两个缺陷：Windows CRLF 导致 `/bin/bash^M`；`reboot()` 未走 `sudo=True` 且缺少 boot_id 校验。H11 当时因重启后未使能记 `[~]`；2026-12-07 已由生产 `run_upgrade()` + CO0 复检路径端到端通过（§3.36）。见 `docs/HARDWARE_TESTS.md §3.4`。
    - 2026-12-04 H7 流程固化为 `scripts/hardware_firmware_upgrade.py`：`--preview-only` 只读预览；实际安装必须同时提供 `--confirm-version` 与 `--allow-firmware-write`，且目标必须等于配置。脚本只在内存中启用 firmware，复用生产 `run_upgrade()`。已在 `192.168.1.76` 用只读预览验证（2.7.1 → 计划目标 2.8.2，`READY`，零写操作）。默认读取 `.h7_config.ini`、默认 IP `192.168.1.76`，便于测试台直接复跑。见 `docs/HARDWARE_TESTS.md §7`。
    - 2026-12-04 H8 流程固化为 `scripts/hardware_studio_upgrade.py`：`--preview-only` 只读预览；实际安装必须同时提供 `--confirm-version` 与 `--allow-studio-write`，且目标必须等于配置。脚本只在内存中启用 studio，复用生产 `run_upgrade()` 完成备份、安装、回滚、最多一次重启、复检与 `software-bak` 清理。默认读取 `.h8_config.ini`、默认 IP `192.168.1.76`。同日用 `xarmstudio-aarch64-2.8.0.tar.gz` 完成 `2.8.2 → 2.8.0` 同 major 降级：安装成功，重启后 WebSocket 报告 Studio `2.8.0`；自动六类复检因机械臂未使能失败，人工使能后 strict smoke 复检通过，H8 记 `[x]`。见 `docs/HARDWARE_TESTS.md §3.5、§8`。
    - 2026-12-04 H9 真机通过：strict smoke 确认 Studio `2.8.0` 后，调用生产 `StudioInstaller.cleanup_backup()`，返回 `succeeded=True`、`exit=0`，`software-bak` 已删除；`software` 目录保持 mtime 14:18，Studio 仍为 `2.8.0`。见 `docs/HARDWARE_TESTS.md §3.6`。
    - 2026-12-04 H8 失败回滚真机通过：新增 `scripts/hardware_studio_rollback.py`，把 `/home/uf/install_studio.sh` 建成目录，使备份后的脚本上传失败并触发生产 `_rollback()`。批次返回 `TRANSFER_FAILED`，`software` 恢复且关键文件大小与基线完全一致，`software-bak` 不存在，注入目录与上传包均已清理；失败路径未重启。人工重启并授权使能后 strict smoke 通过，Studio `2.8.0`、firmware `2.8.2`、servo 7×`5.0.19`、end_io `3.1.7`、safe `5.6.15`、pwr `5.6.11`。见 `docs/HARDWARE_TESTS.md §3.7、§9`。
    - 2026-12-04 H12 全部跳过真机通过：新增 `scripts/hardware_all_skipped.py` 与 `.h12_config.ini`（六项目标等于当前版本）。只读预检计划六项全部 `SKIPPED`、`requires_reboot=false`；用只读会话代理运行生产 `BatchManager`，设备状态 `NO_UPGRADE_REQUIRED`、六个模块均 `SKIPPED`、退出码 `0`。批次前后 `boot_id` 一致、锁文件不存在、代理 `blocked` 为空，`writes_performed=false`。见 `docs/HARDWARE_TESTS.md §3.8、§10`。
    - 2026-12-04 H18 Servo 单轴脚本与只读预览：新增 `scripts/hardware_servo_single_axis.py`、`.h18_config.ini` 与 25 例单元测试。脚本用生产 `ControllerFlashTool` 只烧 1 轴，生产 `ServoUpgrader` 不变；实际烧写必须同时提供 `--axis`、`--confirm-version`、`--allow-servo-write` 与 `--ack-platform-recovery`，成功后重启一次并复检所选轴、其它轴保持不变。真机只读预览通过：`servo READY 5.0.19 → 5.0.18`、唯一包解析、目标轴 1、零写操作。见 `docs/HARDWARE_TESTS.md §3.9、§11`。
    - 2026-12-04 H18 单轴烧写真机通过（axis 1）：`ALL_SUCCEED_FLAG:T`、board 1 退出码 0、Ymodem 完成、重启 57.7s 恢复；首次复检因机械臂未使能返回 code 10，操作员授权使能后 strict smoke 通过：axis 1=`5.0.18`，axis 2..7=`5.0.19`，firmware/studio/end_io/safe/pwr 未变。设备处于混合 servo 版本；完整 7 轴后续在 §3.16 完成。H23 恢复流程未触发。见 `docs/HARDWARE_TESTS.md §3.10`。
    - 2026-12-04 H18 全轴脚本：新增 `scripts/hardware_servo_full_upgrade.py` 与 23 例单元测试。脚本复用生产 `run_upgrade()`，只启用 servo，模块为 `READY` 时按 `ServoUpgrader` 的 `1..axis_count` 烧写全部关节；实际烧写必须同时提供 `--confirm-version`、`--allow-full-axis-write` 与 `--ack-platform-recovery`，失败即停且不继续烧剩余轴。只读预览通过：计划 `servo READY`、目标 `5.0.18`、`axes_to_flash=[1..7]`；后续预览增加 `motor-enable-states` 探针。见 `docs/HARDWARE_TESTS.md §3.11、§12`。
    - 2026-12-04 H18 全轴两次失败并定位根因：两次都在第一个选中的轴返回 `ALL_SUCCEED_FLAG:F`（约 19s），设备进入驱动已切换、服务停止状态。第一次误判为 axis 1 同版本重烧，曾增加逐轴跳过；第二次已跳过 axis 1，axis 2 的正常降级仍然失败，排除该假设。项目负责人确认根因是**机械臂仍处于使能状态**，生产工具要求“按急停再松开”断使能。修复：移除同版本跳过；`ControllerFlashTool` 在上传前读取 SDK rich 上报的 `motor_enable_states`，任一轴使能/未知/读取失败都拒绝烧写（`DEVICE_NOT_DISABLED` / `DEVICE_READ_FAILED`）；单轴/全轴脚本预览增加 `motor-enable-states`。新增回归测试覆盖使能阻断、未知状态、轴覆盖不足。实机只读预览确认 `motor-enable-states` 字段可用（当前全部断使能）；设备 7 轴已被现场烧到 `5.0.18`（非本工具全轴路径），固定目标下计划 `SKIPPED`。门禁反例已在实机通过：使能状态下以目标 `5.0.19` 执行实际全轴命令，1.5s 内返回 `DEVICE_NOT_DISABLED`，未上传、未烧写、未重启。本工具全轴写路径随后在 §3.16 验证。见 `docs/HARDWARE_TESTS.md §3.12–§3.16`。
    - 2026-12-04 H18 全轴 7 轴烧写通过（目标 5.0.19）：可读断使能状态下生产 `run_upgrade()` 完成 7 轴 `5.0.18 → 5.0.19`，批次 192.07s，控制器重启；自动复检因未及时使能返回 code 10（不是烧写失败），操作员在 Studio 使能后只读复检 7 轴全部 `5.0.19`。另修复复检异常时丢失已执行模块结果；SDK 适配器对 code 10 增加急停/未使能提示。断使能需用 Studio（state 0），急停 state 4 会让版本不可读。见 `docs/HARDWARE_TESTS.md §3.16`。
    - 2026-12-04 H19 End IO 真机烧写（新版 3.x → Boot ID 9）：新增 `scripts/hardware_end_io_upgrade.py`、`configs/.h19_config.ini` 与 23 例单元测试；脚本复用生产 `run_upgrade()`，只启用 end_io，由生产 `EndIOUpgrader` 烧写 9 号板。使能状态下完成 `3.1.7 → 3.1.6`：模块 INSTALLED、批次 50.29s、控制器重启；自动复检因机械臂未使能返回 code 10（不是烧写失败），操作员在 Studio 使能后只读复检 `end_io 3.1.6`，servo 7×5.0.19、firmware 2.8.2、studio 2.8.0、safe 5.6.15、pwr 5.6.11 未变。门禁现只用于 Servo（板号 1-7）；末端板使能状态下可烧写（v1.56）。V1.x → Boot ID 1 路径需另一块 V1.x 末端板（H40），H19 记 `[~]`。见 `docs/HARDWARE_TESTS.md §3.18、§13`。
    - 2026-12-04 H20 Safe/PWR 脚本与只读预览：新增 `scripts/hardware_safe_pwr_upgrade.py` 与 29 例单元测试；一次只启用 safe 或 pwr 之一，复用生产 `run_upgrade()`。配置文件按模块命名：`configs/safe_config.ini`（目标 5.6.14，当前 5.6.15）、`configs/pwr_config.ini`（目标 5.5.4，当前 5.6.11），不使用 H 编号。真机只读预览通过：safe `READY 5.6.15 → 5.6.14`（board 10，48,948 bytes）；pwr `READY 5.6.11 → 5.5.4`（board 11，36,388 bytes）；零写操作。实际烧写待执行。见 `docs/HARDWARE_TESTS.md §14`。
    - 2026-12-04 H20 真机结果与 PWR 异常：Safe `5.6.15 → 5.6.14` 烧写完成（模块 INSTALLED、批次 105.42s），自动复检因未使能 code 10，操作员使能后只读复检 safe 5.6.14、其它版本未变。PWR `5.6.11 → 5.5.4` 烧写完成（模块 INSTALLED、批次 94.17s），重启后控制器 `state=(0,5)`、`motor_enable_states` 全 -1、servo 版本 code 10、`power_board_version=[0,0,0,0,0,0]`；操作员使能无效，按 H23 硬重启后仍为 state 5。PWR 升回 5.6.11 因预检无法读版本而未执行任何写操作（AGENTS 规则 2）。按 H23 停止工具写操作，交平台/硬件恢复；H20 记 `[~]`。`configs/pwr_config.ini` 已加警告，禁止再次执行 5.5.4 目标。见 `docs/HARDWARE_TESTS.md §3.19、§3.20`。
    - 2026-12-07 PWR 应急恢复完成：项目负责人明确授权底层恢复路径，新增 `scripts/hardware_pwr_recovery.py`。该路径跳过 `PreflightService` 的整包版本读取（控制器 not ready），但仍校验身份、控制器型号、架构、PWR 包唯一匹配与 SHA256；必须同时提供 `--allow-pwr-recovery-write` 与 `--ack-preflight-bypass`。烧写 11 号板 `5.5.4 → 5.6.11`：`ALL_SUCCEED_FLAG:T`、YMODEM 成功、重启等待 100.59s；复检 `power_board=(0,[5,6,11,5,6,14])`，即 PWR 5.6.11、Safe 5.6.14。控制器仍 `state=(0,4)`、error_code 2、电机全断使能，servo/tgpio 因 state 4 暂不可读；操作员松开急停并在 Studio 使能后，`hardware_smoke --strict` 通过：firmware 2.8.2 / studio 2.8.0 / end_io 3.1.6 / safe 5.6.14 / pwr 5.6.11 / servo 7×5.0.19。见 `docs/HARDWARE_TESTS.md §3.21、§15`。
    - 2026-12-07 XI1305 临时兼容（方案 A）：新增可选 `[common] allow_arm_models` 与 CLI `--allow-arm-model`。只放宽 `ensure_upgrade_supported()` 的机型门禁；SN 格式/代际、SN→轴数交叉校验、控制器 SN/型号、架构、版本、包、跨 major 与设备锁全部保留；计划 `warnings` 记录临时例外。默认空，正式支持仍是 XS1305 + DG1000。`hardware_smoke.py` 增加同名参数。实机只读验证：设备 SN `XI130504F56A13`、axis=6、device_type=6；`hardware_smoke --plan --allow-arm-model XI1305` 通过；H18 预览 `servo READY 5.0.19 → 5.0.18`、`axes_to_flash=[1..6]`。未执行任何写操作，XI1305 仍未完成真机写路径验收。见 `docs/HARDWARE_TESTS.md §16`、`docs/CONFIGURATION.md`。（2026-12-10 更新：XF/XI/XS 1305 已正式支持，`allow_arm_models` 仅为未来机型预留。2026-12-11 更新：主 CLI 的 `--allow-arm-model` 已移除，配置项保留。）
    - 2026-12-07 Safe/PWR 次版本配对提示：平台反馈 Safe 与 PWR 驱动应尽量保持次版本（`major.minor`）相同，差距过大可能不兼容。`PreflightService.build_plan()` 在本次运行涉及 Safe/PWR 至少一项时，比较升级后的生效版本（`READY` 取目标、`SKIPPED`/未启用取当前），次版本不一致写入计划 `warnings`，**不阻断**；新增两例单测。H20 PWR 5.5.4 事故根因仍待平台最终确认。见 `docs/MODULES.md §2/§6`、`docs/TESTING.md`、`docs/CONFIGURATION.md`。
    - 2026-12-07 控制台逐步进度日志：新增 `progress_logger(ip, module)`；批次、预检（连接/架构/身份/版本/选包）、计划摘要、加锁、逐模块 `i/N`、Studio 上传/备份/安装/校验/回滚、驱动板逐板烧写、重启、复检、清理与批次汇总均输出 INFO/WARNING/ERROR 日志；`docs/DEVELOPMENT.md §9` 记录必须覆盖的步骤与脱敏要求。新增日志单测，全量 `911 passed`。H13 仍搁浅（Studio 安装因磁盘空间失败，已清理残留并等待控制器重启后复检）。
    - 2026-12-07 H13 真机通过（XI1305 + DG1000）：三轮手动真实 Ctrl+C 覆盖四个安全边界。第 1 轮预检期间取消 → `STOPPED (stage: lock)`、无锁无写；第 2 轮 Studio 安装期间取消 → 安装继续完成（79.9s）、Safe 前停止、不重启；第 3 轮 Safe 烧写期间取消 → 板 10 烧写仍完成（21.0s）、重启检查处 `STOPPED (stage: reboot)`、不重启。strict smoke 复检 firmware 2.8.2 / studio 2.8.2 / servo 6×5.0.19 / end_io 3.1.7 / safe 5.6.15 / pwr 5.6.11。发现：Studio 安装后服务未自动重启、18330 探测落空会误选旧密码导致 SSH 认证失败；`software-bak` 已通过生产 `cleanup_backup()` 清理（exit 0），清理后 strict smoke 仍通过。见 `docs/HARDWARE_TESTS.md §3.22`。
    - 2026-12-07 H14 单台机械臂场景通过（`[~]`）：`configs/.h14_config.ini` 六项全等于当前版本，`configs/.h14_ips.txt` 用不可达 `192.168.1.199` + 真实 `192.168.1.76`。第 1 台 8.4s 后 `FAILED [CONNECTION_FAILED]`，第 2 台随后重新建会话、重读身份/版本，全部 `SKIPPED`、`NO_UPGRADE_REQUIRED`；批次 1/2 成功、退出码 1，真实机械臂未加锁/未写/未重启。两台真实机械臂的时间线待第二台设备补测。另：`configure_logging()` 压低 paramiko 日志，避免连接失败 traceback 污染控制台。见 `docs/HARDWARE_TESTS.md §3.23`。
    - 2026-12-07 H15 重跑语义通过：连续两个独立 CLI 进程均重新连接、重新识别、重新读六类版本、重新生成计划；六项全部 `SKIPPED`，`NO_UPGRADE_REQUIRED`，各 1.2s，退出码 0；未加锁、未写、未重启。H13 部分状态重跑也按实时版本跳过（studio 2.8.2 skip、safe 5.6.14→5.6.15），未沿用旧计划。见 `docs/HARDWARE_TESTS.md §3.24`。
    - 2026-12-07 H16 退出码与汇总通过：无需升级 `NO_UPGRADE_REQUIRED` → 0；模型门禁阻断 `BLOCKED [DEVICE_IDENTITY_INVALID]` → 1；不可达 IP `FAILED [CONNECTION_FAILED]` → 1；不存在的配置 `CONFIGURATION_INVALID` → 2；缺失 package_root `RESOURCE_INVALID` → 2；H13 的 `STOPPED` → 1。CLI 汇总包含批次成功数、设备状态、逐模块状态与错误/警告。本次未执行新的写升级，成功升级的 0 由单测与既有生产 run_upgrade 记录覆盖。见 `docs/HARDWARE_TESTS.md §3.25`。
    - 2026-12-07 H17 真实并发锁冲突通过：两个独立 OS 进程，A（`h17-holder`）持锁 6s，B（`h17-contender`）尝试加锁得到 `DEVICE_BUSY`；B 未删除/覆盖锁，锁内 client_id 仍为 A；A 主动释放后锁为 `LOCK_ABSENT`。同 client_id 的 HELD 路径由 H6 覆盖。见 `docs/HARDWARE_TESTS.md §3.26`。
    - 2026-12-07 H21 真实输出解析通过：新增 `scripts/hardware_flash_output_probe.py`，在真机调用真实 `flash.py` 的空 servo 列表路径（`flash_joint_firmware(6, [])`）。该路径在驱动切换前返回 False，不 kill、不 rmmod/insmod、不打开串口、不烧写、不重启；`finally` 仍输出 `ALL_SUCCEED_FLAG:F`，进程退出码 0。`evaluate_flash_output()` 判定 `flag=F`、`succeeded=false`、`FLASH_PROTOCOL_FAILED`，满足“退出码 0 但标记 F 仍判失败”。成功输出用 H18 axis 1 与 PWR recovery 的真机归档 `output_tail` 回放为 T + SINGLE T；样本在 `tests/fixtures/flash_output/`，新增 6 例真实输出判定测试与 8 例探针测试。见 `docs/HARDWARE_TESTS.md §3.27`。
    - 2026-12-07 H24 `flash_retry=0` 通过（真机 `auth.log` 回查）：读取控制器 `/var/log/auth.log.1`，按本工具的 sudo 包装形式 `/bin/sh -c python3 .../flash.py` 统计 2026-12-04 H18 两次全轴失败窗口。第一次 16:22:35 只有 1 条 `flash.py 7 1 0 600`，第二次 17:27:42 只有 1 条 `flash.py 7 2 0 600`；失败后均无第二次调用。对比 16:55 的同板 5 次调用来自 `/usr/bin/python3` 直接调用，命令形式不是本工具的 `/bin/sh -c` 包装；其 3 软 + 2 硬序列与生产工具重试一致，不是本工具行为。代码侧 `_parse_flash_retry` 与 `UpgradeContext` 强制 0，`ControllerFlashTool` 失败即 break；`test_flash_never_retries` 锁定单次调用。未触发新的烧写失败。见 `docs/HARDWARE_TESTS.md §3.28`。
    - 2026-12-07 H25 板号范围拒绝通过：新增 `scripts/hardware_board_scope_probe.py`，只读读取架构/身份，用 `NoIoSession` 代理阻断远端命令、上传与电机状态读取，再对 `[8]`、`[12]`、`[1, 8]` 调用生产 `ControllerFlashTool.flash()`。三个用例均在 `check_boards` 返回 `FLASH_PROTOCOL_FAILED`，`boards_executed=0`，`remote_commands/uploads/motor_enable_reads` 均为 0；混合列表不会先烧写合法的板 1。新增 5 例单元测试。未写设备。见 `docs/HARDWARE_TESTS.md §3.29`。
    - 2026-12-07 H26 上传中断注入通过（L3 首个）：新增 `scripts/hardware_upload_interrupt.py`，用 `InterruptingTransport` 包装真实 `ParamikoSshTransport`，在固件包上传到 25% 时抛错并关闭连接。真机：19,476,480 bytes 在 4,882,432 bytes 中断，安装报告 `TRANSFER_FAILED`、`failure_step=transfer`，步骤只有 `check_package`；无 `upload_script`/`run_install`、无 reboot；安装日志 stat 前后一致；测试残包已删除。注入会话仅尝试 `uname -m` 与清理命令，后者被阻断。正常会话先加锁、最后释放。新增 15 例单元测试。见 `docs/HARDWARE_TESTS.md §3.30`。
    - 2026-12-07 H27 命令执行中断注入通过：新增 `scripts/hardware_command_interrupt.py`。真机两用例：`sleep 30` + 1s 超时 → `RemoteCommandError`（1.04s）；执行 0.5s 后关闭 SSH → `RemoteCommandError`"did not return an exit status"（0.50s）；新会话重连成功，无写操作。首轮暴露两个传输层边界并修复 `paramiko_transport.py`：`socket.timeout` 给出明确超时信息；`recv`/stderr/exit-status 的 `SSHException/OSError/EOFError` 统一转 `RemoteCommandError`；`recv_exit_status() < 0` 不再当普通退出码。新增 8 例探针测试与 4 例传输层测试。见 `docs/HARDWARE_TESTS.md §3.31`。
    - 2026-12-07 H28 重启等待中断注入通过：新增 `scripts/hardware_reboot_wait_interrupt.py`。真机只下发一次 `sudo reboot`，等待阶段注入 `ConnectionError`；`RebootService` 返回 `attempted=true/ready=false`、`waited_s=0.834`，`reboot_calls=1`、`wait_calls=1`，未重发重启。SSH 端口 3.0s 后关闭，设备自行恢复，`boot_id` 改变，journal 只增加 1 次启动；全程无升级/上传/烧写/使能。首轮暴露 H27 加固回归：`RemoteCommandError` 未被 `reboot()`/`RebootService` 当作预期断连，导致正常重启被上抛；已修复并补回归测试。另有恢复阶段 SSH 未稳定时的换会话重试，以及 `auth.log` 关机丢记录后改以 journal 为准。新增 19 例单元测试。见 `docs/HARDWARE_TESTS.md §3.32`。
    - 2026-12-07 H29 控制器磁盘不足注入通过：新增 `scripts/hardware_disk_full.py`，用 `/dev/full` 触发真实内核 `ENOSPC`，不填满真实分区。真机：预检 `dd` 确认 `No space left on device`；真实 19,476,480 bytes 固件包上传到 `/dev/full` 失败，安装报告 `TRANSFER_FAILED`、`failure_step=ssh`、步骤只有 `check_package`；无 `chmod`/安装脚本/烧写/重启；安装日志 stat 前后一致，测试脚本不存在，设备锁已释放。新增 15 例单元测试。见 `docs/HARDWARE_TESTS.md §3.33`。
    - 2026-12-07 H30 包损坏本地预检通过：新增 `scripts/hardware_corrupt_package.py`，全程不连接设备（SpyFactory 记录并拒绝 open）。截断归档 → `RESOURCE_INVALID`、CLI `--check` exit 2、`run_upgrade` 在 `open_calls=0` 时阻断。生产工具审计：`xarm_new_product_tool` 没有 SHA256/MD5 防篡改，只比对上传文件大小（`common/transport/ssh.py:289`），Studio 关键文件大小相等检查还被注释（`handlers/tools/cmds/remote_cmd.py:383-401`）；按用户确认，本工具与其一致，SHA256 仅报告留痕，不拦截结构合法但内容被改动的包。同时修复：`run_upgrade()` 在连接前执行本地资源预检；固件/Studio/驱动归档读取捕获 `EOFError`，截断包不再抛裸异常。新增 11 例单元测试。见 `docs/HARDWARE_TESTS.md §3.34`。
- [x] **SHA256 防篡改范围确认（H30）**：生产工具没有发布包 SHA256/MD5 校验或签名；SHA 只用于报告留痕。按用户 2026-12-07 指示，不新增防篡改校验。若后续平台要求，需先定义 manifest/签名格式。
- [x] **H43 CO0 置高 + 复检（通过）**：新增 `scripts/hardware_co0_enable_probe.py` 与 20 例单元测试，并把 CO0 路径接入生产 `VerificationService`（`Co0VerificationOutput`）。生产工具没有 CO0 / `set_cgpio_digital` 逻辑，本项为新增流程。真机确认：`set_cgpio_digital` 返回 code 1 但回读已生效；置高 CO0 后 servo 6 轴 `5.0.19` 与 end_io `3.1.7` 均可读，实测 servo 1.242s、end_io 0.002s，**无需 `motion_enable`**。生产 `VerificationService` 在首次读取失败后自动置高 CO0、重试成功，并恢复 CO0=0、电机断使能。当前控制器仍有 `error_code=2`（急停 IO），完整使能路径未执行。2026-12-07 已用真实 `run_upgrade()` 完成 H11 端到端六类复检，见 `docs/HARDWARE_TESTS.md §3.36`。
- [x] **H11 生产 run_upgrade 重启后六类复检（通过）**：新增 `scripts/hardware_post_reboot_verify.py` 与 13 例单元测试；`run_upgrade()` 增加可选 `factory` 注入，仅用于测试台会话包装。真机：`configs/.h11_config.ini` 让 Studio `2.8.2 → 2.8.0` 成为唯一 READY 项，六项全部启用；生产编排安装 Studio（58.6s）后只重启一次（等待 132.3s，boot_id 变化），重启后首次读版本因 servo code 10 失败，`VerificationService` 自动置高 CO0 并重试成功。复检结果：studio `VERIFIED 2.8.0`，firmware `2.8.2`、servo `5.0.19`、end_io `3.1.7`、safe `5.6.15`、pwr `5.6.11` 均 `SKIPPED` 且未变化；CO0 恢复 0、电机 6 轴断使能、清理完成、批次 `SUCCESS`、退出码 0、总耗时 201.1s。测试台因控制器 `error_code=2` 在身份读取后切换 CO0；该注入是当时的验证方式。生产现已提供显式受控的 `preflight_co0` 开关（H44），默认仍关闭；未开启时升级前 servo/end_io 不可读仍会阻断。见 `docs/HARDWARE_TESTS.md §3.36`。同日已用 `configs/.h11_restore_config.ini` 把 Studio 恢复到 `2.8.2`（§3.37）。
- [x] **H44 受控生产预检 CO0（通过）**：`CommonConfig.preflight_co0` 默认 false；配置文件 `common.preflight_co0 = true` 或 CLI `--allow-preflight-co0` 才启用。`PreflightService.build_plan()` 开启后按“读架构 → 置 CO0 高 → 读身份并校验 → 拉低/拉高 → 轮询版本 → 恢复 CO0 → 解析包”执行；恢复失败或任一校验失败不进入模块写。真机（`error_code=2`、未使能）：生产预检成功读取 servo/end_io 并生成完整计划，studio READY `2.8.2 → 2.8.0`，CO0 恢复 0，无锁/上传/安装/烧写/重启/使能/运动。新增 `scripts/hardware_preflight_co0.py`、`configs/.h44_preflight_co0.ini`，补充预检/配置/CLI 单元测试。见 `docs/HARDWARE_TESTS.md §3.38`。（2026-12-11 更新：主 CLI 的 `--allow-preflight-co0` 已移除，配置项 `common.preflight_co0` 保留。）
- [x] **H45 生产 preflight_co0 完整 run_upgrade 与恢复（通过）**：用生产 CLI 跑通“预检 CO0 → Studio 安装 → 单次重启 → 六类复检”。升级 `configs/.h44_preflight_co0.ini`（配置开关）Studio `2.8.2 → 2.8.0`，`SUCCESS`、195.6s、退出码 0；恢复 `configs/.h11_restore_config.ini` + `--allow-preflight-co0`（CLI 开关）Studio `2.8.0 → 2.8.2`，`SUCCESS`、143.5s、退出码 0。两次预检均由生产 CO0 路径读取 servo/end_io，重启后复检首次 code 10 后自动置高 CO0 重试成功，CO0 均恢复 0。最终只读检查：Studio `2.8.2`、CO0=0、GPIO 0/0、电机 6 轴断使能、`state=4`、`error_code=0`；未清错、未额外重启、未使能、未运动。见 `docs/HARDWARE_TESTS.md §3.39`。（2026-12-11 更新：主 CLI 的 `--allow-preflight-co0` 已移除，配置项 `common.preflight_co0` 保留。）
- [x] **确认末端板 V1.x / 新版 Boot ID 判定依据（代码）**：`joint_update2.py:167` 的规则为 `io_version[0] == '1'` → `AA 01`，否则 `AA 09`。生产配置 `config.py:77-80` 证明 1.x = 旧 tgpio、2.x/3.x = 新版（1300/Lite6/850），判定依据与代码分支一致。旧代码按首字符判断，`'*.*.*'` 会误选 Boot ID 9、`10.x` 会误判为 1；新项目必须按解析后的 major 判断（1→1，2/3→9，其余阻断）。详见 `protocol-confirmation.md §5.2`。
- [ ] **实机验证末端板 Boot 进入行为**：需一块已知 V1.x 末端板和一块已知新版末端板，在维护窗口、急停释放、授权使能、恢复流程确认后，分别验证 `AA 01` / `AA 09` 确实进入 Boot。2026-12-02 时 `192.168.1.76` 为 XS1303、急停 IO 触发（err=2），`get_tgpio_version()` 返回 `(10, '*.*.*')`；2026-12-04 该 IP 已换为 XS1305，六类版本可读，但 Boot 行为仍未验证。未执行 Boot/串口/烧写/驱动切换。
- [x] **向需求方回写两处修正**：固件版本改用 `xarm.version_number`；安全/电源版本改用 `arm.get_power_board_version()` 前 3 位/后 3 位，`get_tgpio_version()` 仅用于 End IO。回写文档见 `docs/REQUIREMENTS_CORRECTIONS.md`（含生产代码行号、SDK 返回结构、实机样本和验收用例）。**待需求方确认后合并回需求/验收文档。**
- [x] **确认客户对跳过退出码和烧写重试策略的最终约定**（2026-12-02 已确认）：正常同版本跳过和 `NO_UPGRADE_REQUIRED` 返回 `0`，不重启，不设独立跳过退出码；失败/阻断/停止返回 `1`。生产 wrapper 的 5 次调用和软/硬复位重试不移植；`flash_retry` 固定为 `0`，配置加载器和 `UpgradeContext` 拒绝非 `0`。见 `UPGRADE_FLOW.md §7`、`DRIVER_FLASH.md §7`、`MODULES.md §6` 第 17/18 项。
- [x] **确认多 IP 批次失败隔离约定**（2026-12-02 已确认）：单台设备失败只停止该设备，关闭会话后继续下一台；下一台重新创建会话、重新识别并读取版本，不复用失败状态；批次汇总仍返回非零退出码不影响继续执行。Ctrl+C 例外，不启动后续 IP。见 `UPGRADE_FLOW.md §5`、`MODULES.md §6` 第 19 项。

交付：`docs/protocol-confirmation.md`、协议样本、`flash.py` 阅读记录和剩余待确认项清单。

**真机核验执行表：`docs/HARDWARE_TESTS.md`**（H1–H45，按只读 / 写操作 / 驱动烧写 / 故障注入 / 型号矩阵分级）。只读联调脚本 `scripts/hardware_smoke.py` 覆盖 H1–H5，不获取设备锁、不写设备；H6 锁联调脚本 `scripts/hardware_lock_smoke.py`，需 `--allow-lock-write` 且只在维护窗口执行；H7 固件安装脚本 `scripts/hardware_firmware_upgrade.py`，先用 `--preview-only`，实际安装需 `--confirm-version` 与 `--allow-firmware-write`；H8 Studio 安装脚本 `scripts/hardware_studio_upgrade.py`，参数相同，授权旗标为 `--allow-studio-write`；H8 失败回滚脚本 `scripts/hardware_studio_rollback.py`，先用 `--preview-only`，实际注入需 `--confirm-version` 与 `--allow-rollback-test`，测试后需人工重启。

## Phase 1：工程骨架

- [x] 建立 src layout、pyproject、依赖和质量工具。
- [x] 建立 Domain 模型、Enum、异常体系。
- [x] 建立配置加载和校验。
- [x] 建立日志系统及脱敏测试。
- [x] 建立 CLI/API 空实现。
- [x] 建立 CI 或本地质量检查脚本。

验收：无真实设备连接时，单元测试和 CLI `--help` 可运行。

验收记录（2026-12-03）：

- `python scripts/check.py` → ruff、ruff format、mypy、pytest 全部通过，`120 passed`。
- `PYTHONPATH=src python -m xarm_upgrader --help` / `--version` → 退出码 `0`。
- `PYTHONPATH=src python -m xarm_upgrader --check` → 校验 11 个本地资源路径，输出 `No device connection was attempted.`。
- `BatchManager.run()` 在打开任何设备会话前抛出 `NOT_IMPLEMENTED`，符合 Phase 1 骨架边界。
- Domain 层无第三方 I/O 依赖（无 `xarm` / `paramiko` / `serial` 导入）。
- 本次未连接设备，未执行任何写操作。

## Phase 1.5：从旧项目移植（v1.1 新增，按 REUSE_MAP §12 检查清单验收）

- [x] `ssh/transport.py`：移植 `SSHTransport`，去掉 `report_que`、`known_hosts` 删除、硬编码密码；`upload` 改为同步返回 + 进度回调。
  - 2026-12-03 完成：新增 `infrastructure/ssh/paramiko_transport.py`（`ParamikoSshTransport`）。paramiko 延迟导入；host key 默认 `RejectPolicy`、可用专用 known_hosts；连接/命令/上传全部显式超时；命令输出按墙钟 deadline 轮询、上限 64 MB；sudo 密码经 stdin 写入 `sudo -S -p '' sh -c <quoted>`，不进入命令字符串/结果/日志；上传校验远端 `st_size` 与本地一致，拒绝相对路径和 `..`；`close()` 清空密码且不掩盖先前异常。新增 `tests/unit/test_ssh_transport.py`（12 例，fake paramiko）。
- [x] `ssh/command.py`：同步 `run()`，显式超时，sudo 不泄露密码到日志。
  - 2026-12-03 完成：新增 `SshCommandRunner`，包装 `SshTransport.execute()`。`run()` 不因非零退出码抛异常，保留退出码供上层判断；`run_checked()` 在非零时抛 `RemoteCommandError`，异常消息仅含退出码与截断（400 字符）、脱敏后的 stderr，不含命令原文。超时非正值或空白命令在执行前拒绝。不拼接脚本、不插入密码、不做隐式重试。新增 `tests/unit/test_ssh_command.py`（8 例）。
- [x] `sdk/adapter.py`：按 §3 表格封装 6 个读取接口；`ret != 0` 抛 `DeviceReadError`。
  - 2026-12-03 完成：新增 `XArmSdkAdapter` + `SdkLike` 协议。固件读 `version_number`；关节按 `axis` 逐轴调 `get_servo_version(i)`；末端 `get_tgpio_version()`；电源/安全 `get_power_board_version()` 前三位/后三位；SN、轴数、机型读属性。所有返回值校验 `code == 0` 且可解析，`*.*.*`、结构异常、非整数、空 SN 均抛 `DeviceReadError`；不调用 `clean_error()`，不跳过失败轴。新增 `tests/unit/test_sdk_adapter.py`（13 例，假 SDK）。
- [x] `xarm_controller/identity.py`：SN 规则、轴数映射、`islite6controller` 判定。
  - 实现位于 `devices/xarm_controller/identity.py`（`read_controller_identity` / `expected_axis_count`），规则本体在 `domain/policies/identity.py`；测试 `tests/unit/test_xarm_controller_identity.py`（9 例）与 `tests/unit/test_identity.py`。
  - 2026-12-03 复核时发现该条目一直未勾选，但实现与测试均已就位（`9 passed`）。运行时轴数以 SDK `xarm.axis` 为准，SN 映射只作交叉校验；旧代码 `sn[1]=='X' → 6` 分支未移植。
- [x] `xarm_controller/version_reader.py`：移植 `get_board_version` 的读取部分，转 `Version`。
  - 2026-12-03 完成：新增 `XArmControllerVersionReader`，组合 SDK 适配器与 Studio 配置读取。SDK 部分：固件 `version_number`、逐轴 servo、末端 tgpio、电源/安全（一次读取拆分）。Studio：SSH 读 `xarm_config.json`，`parse_studio_config()` 只接受已解码文本，去掉旧代码 `json.loads(encoding=)` 的 3.9+ 报错。`read()` 在 Studio 失败时只记 warning，不阻断 Agent 其他模块；`read_strict()` 用于重启后复检，任何 warning 抛 `VerificationError`。电源/安全只读一次，servo 每轴一次。新增 `tests/unit/test_version_reader.py`（12 例）。
  - **2026-12-03 后续修正**：SSH 配置读取被实机否证，Studio 版本改为 WebSocket `get_studio_info`；上句的 SSH 实现仅保留为历史记录，当前实现见 `version_reader.py` 与 `docs/MODULES.md` 的 Studio 小节。
- [x] `firmware/installer.py`：移植 `install_script`，脚本经 SFTP 上传；`axis`/`device_type` 强制来自设备。
  - 2026-12-03 完成：新增 `FirmwareInstaller`。按旧项目 `firmware.py:66-153` 与 `262-348` 移植：上传包为 `/home/uf/xArm/tmp-xArmController` → SFTP 上传安装脚本 → `chmod` → 执行 `<script> <pkg> <target> <axis> <type>` → 清理脚本。**不用 `echo '<脚本>' > file`**（旧缺陷）。`axis`/`device_type` 强制来自 `DeviceInfo`，缺失或非正数直接拒绝，不回退配置默认值。每步检查退出码，失败写入 `failure_step` 与 `error_code`。不在此重启控制器。新增 `tests/unit/test_firmware_installer.py`（12 例）。
  - 2026-12-03 保守验证补充：安装脚本**未在真机执行**。新增 `scripts/rehearse_install_script.py` 在本地沙箱内预演脚本（路径白名单替换，不连设备、不写生产路径），并给 `FirmwareInstaller.install()` 加 `context.dry_run` 分支（只校验、不上传、不执行）。预演通过：脚本以 0 退出并正确生成控制器与运行文件；缺控制器二进制的包以 1 退出且不写目标目录。新增 `tests/unit/test_rehearse_install_script.py`（9 例）与 2 例 dry-run 测试。真机侧行为（`/bin/sh`、`sudo`、`chmod`、现有软链状态）仍待维护窗口确认。
- [x] `studio/installer.py`：移植 `install_offline`，**修复回滚逗号、检查备份返回值、恢复大小比对、安装后写回 `release_config.json`、备份延迟到复检后清理**。
  - 2026-12-03 完成：新增 `StudioInstaller`（`install` / `cleanup_backup`）、`studio/package.py`（双层包结构校验与关键文件大小）与 `studio/script.py`（安装脚本逐字移植）。流程：包结构校验 → 残留备份检查 → 停进程 → 上传包 → `chown` + `mv software software-bak`（**逐步检查退出码**）→ SFTP 上传脚本 + `chmod` → 执行 `<script> <pkg> /home/uf/.UFACTORY/xarm` → 4 个关键文件**存在且大小等于包内大小** → 写回 `release_config.json`。成功保留 `software-bak`，只在 `cleanup_backup()` 显式调用时删除。
  - **修复的旧缺陷**：回滚三条命令拆开逐条执行并检查（旧代码缺逗号会连带删掉备份）；备份失败立即中止；恢复被注释掉的大小比对；备份清理延迟到复检后；`echo '<脚本>' > file` 改为 SFTP；去掉 `json.loads(encoding=)`。
  - **额外两处有意偏离生产**：① 残留 `software-bak` 存在时拒绝安装（生产每次无条件 `rm -rf`，会删掉上一轮唯一回滚点），返回 `STUDIO_BACKUP_EXISTS`；② 关键文件校验改用 POSIX `wc -c`，不依赖 GNU `stat -c`。
  - **发现并修复的自身缺陷**：备份建立前失败时不能回滚（否则 `rm -rf software` 会删掉仍在使用的现场目录）；写回配置必须用安装前留存的基线（安装脚本会用包内损坏的 `release_config.json` 覆盖现场）。`release_config.json` 损坏时不覆盖，写入 `warnings`。
  - 离线预演：新增 `tests/unit/test_studio_script_rehearsal.py`（4 例，本机沙箱，不连设备），确认两层解包、关键文件落位、旧 `software` 被替换、缺关键文件以 1 退出；并锁定"`config` 目录缺失时 `mv` 失败但脚本仍以 0 退出"这一生产脚本既有行为。
  - 新增错误码 `STUDIO_INSTALL_FAILED` / `STUDIO_ROLLBACK_FAILED` / `STUDIO_BACKUP_EXISTS`。新增 `tests/unit/test_studio_package.py`（9 例）、`tests/unit/test_studio_installer.py`（23 例）。**未在真机执行**。
- [x] `drivers/flash_tool.py`：按生产逻辑（`DRIVER_FLASH.md §9.1`）移植上传/解压/调用契约；失败不恢复驱动/服务、不自动重启；`flash_retry=0`；以 `ALL_SUCCEED_FLAG:T` + 退出码双判据。
  - 2026-12-03 完成：新增 `ControllerFlashTool.flash(device, context, boards, io_version=...)` 与 `FlashSession` / `BoardFlashResult`。流程：本地校验 `arm_tool.tar.gz`（必须含 `flash.py` / `joint_update2.py` / `ymodem.py`）→ 上传为 `/home/uf/tmp-joint-flash-tool` → `rm -rf` 旧目录 + `tar -xhvf ... -C /home/uf` → 按板号上传固定远端名 → 每板执行一次 `sudo python3 .../flash.py <axis> <board> 0 600 [io]`。**解压显式加 `-C /home/uf`**，不依赖 SSH 会话工作目录（生产工具依赖默认 cwd）。
  - **双判据**：`ALL_SUCCEED_FLAG:T` 必须出现且唯一，**同时**退出码为 0，并额外检查 `SINGLE_SUCCEED_FLAG`。比生产更严格：生产一旦看到 `T` 就不再重置、也不检查退出码。
  - **已核实的关键事实**：随包 `flash.py` 的 `__main__` 没有 `sys.exit(succeed)`（`flash.py:196-215`），烧写失败时退出码仍为 0。退出码只能拦住解释器崩溃，不能证明成功；已在模块 docstring、报告与测试中写明。
  - **失败处理**：任一板失败立即停止后续板；不重试（无任何 `for _ in range` 循环）；不执行 `rmmod`/`insmod`/`modprobe`/`reboot`/`systemctl`（有回归测试）；`needs_manual_inspection()` 标记现场可能停在"驱动已切换、服务已停止"。
  - **板号范围**：1-7 关节、9 末端、10 安全、11 电源。板号 8（FT）与 12（基板）显式拒绝，附生产依据（现行工具不上传 `ft_app.bin`，`range(1, 8)`）。
  - **`io_version`**：只有含 9 号板时才必需；不可解析（含 `*.*.*`）直接阻断，且**省略参数**而不是填默认值。生产 `flash.py` 在缺参时默认 `'1.0.0'`，新项目不继承该猜测。
  - 新增 `domain/policies/boot.py`：按解析后的 major 判定 Boot ID（1→1，2/3→9），未知 major 阻断。修复旧代码两个边界错误：`'*.*.*'` 误判为新版、`'10.x'` 误判为旧版。
  - 新增 `tests/unit/test_flash_tool.py`（36 例，含真实 `arm_tool.tar.gz` 成员校验）与 `tests/unit/test_boot_policy.py`（9 例）。**未在真机执行**。
- [x] `drivers/package_rules.py`：移植文件名→版本、前缀常量、目录选择、major 规则；**去掉"取最高版本"**，改为唯一匹配。
  - 2026-12-03 完成：新增 `upgrades/drivers/package_rules.py`。移植 `select_board_file`（`robot_test_cmd.py:511-648`）、`check_version`（`650-745`）、前缀常量（`config.py:158-185`）与目录选择（`825-834`、`871-873`，见 `REUSE_MAP.md §7.3`）。
  - 前缀常量：关节 `ServoGD32F4`、末端 `xArmEndIOApp`、电源 `xArmPwrApp`、安全 `xArmSafeApp`；目录 `driver/servo/xarm1305`、`driver/end_io/xarm1305`、`driver/safe/mini_controller`、`driver/power/mini_controller`（`docs/CONFIGURATION.md §3`）。
  - **四处有意偏离生产**：① 旧代码同类型多文件**取最高版本**（`540`、`563`）→ 改为精确版本唯一匹配，零个/多个候选抛 `PackageResolutionError`；② 旧代码电源/安全版本读不到时**按控制盒 SN 推断 major**（`594-625`）→ 改为阻断（版本未知不得凭 SN 猜测）；③ 候选必须**以固定前缀开头**（旧代码只按 `startswith` 分支、不反过来校验）；④ 用项目 `Version` 取代 `distutils.StrictVersion`。
  - major 校验：目标包 major 必须等于**每一个**当前版本（关节逐轴，对应 `551`、`575`、`600`、`628`）；当前版本不可解析（含 `*.*.*`）或缺失一律阻断。
  - 设备侧校验：仅 aarch64；控制器必须是 DG1000 且 SN 非占位；机械臂侧额外要求 SN 推导机型与设备快照一致（`arm_model_from_sn`）、代际在初版 1305 范围内。
  - 返回的 `Package` 带 `sha256` 与 `size_bytes`（SHA256 仅用于报告留痕，不作内容校验）。
  - 顺带把 `upgrades/package_rules.py` 的 `_validate_readable_package` 公开为 `validate_readable_package`，供驱动规则复用；并把 `tests/support.py` 与 `test_package_rules.py` 中 `end_io/xarm1350` 笔误改为文档规定的 `xarm1305`。
  - 新增 `tests/unit/test_driver_package_rules.py`（32 例）。用仓库真实样本跑通四类选包（关节 5.0.19 / 末端 3.1.7 / 安全 5.6.15 / 电源 5.6.11）。
  - **驱动 BIN 与生产原件比对（2026-12-03 复核）**：四类样本逐一重算 SHA256，**全部与生产工具同名原件一致**（关节 `720178fd...`、末端 `e628715e...`、安全 `c88abebf...`、电源 `5c202c5d...`）。此前记录的"电源包不一致"已确认不成立并更正，见 `docs/protocol-confirmation.md §8.6` 的更正记录。
- [x] `serial/crc16.py`：复用 `crc_modbus`。
  - 2026-12-03 完成：`infrastructure/serial/crc16.py` 保留逐位实现（poly `0xA001`、init `0xFFFF`、反射、低字节先发），补齐 docstring 说明来源与验证方式。
  - **等价性验证**：直接加载旧项目 `handlers/fittings/common_modules/crc16.py` 的真实函数，与本实现比对——全部 256 个单字节输入、全部 65,536 个双字节输入、以及 0/1/2/5/7/13/64/257/1024 字节样本，**零差异**；空输入两边都是 `ffff`。
  - **旧实现的一个易误读点**：旧文件里名为 `CRC_TABLE_H`（注释"CRC 高位字节值表"）的表，实际存的是标准 Modbus 表的**低字节**；`CRC_TABLE_L` 存的是**高字节**。两者在算法里是交叉使用的（`crch = crcl ^ CRC_TABLE_H[index]`），所以结果正确，但按名字去理解会得出相反结论。本实现不复制这张表，直接逐位计算，避免继承这个命名陷阱。
  - 测试从 3 条扩到 40 例：标准 `123456789` → `37 4B`；归档内 10 条旧帧 + 10 条新帧逐条复算；旧工具黄金向量（含 `b"UFACTORY"`）；**全部 65,536 个双字节输入的 SHA256 摘要**（`baf9f39a...`）用于锁死多项式/初值；接口约定（返回 2 字节低字节在前、接受 `bytearray`/`memoryview`、拒绝 `str`）。
  - 范围说明：本模块**不含** Boot 帧构造、串口驱动切换，也不含 Ymodem 的 CRC-CCITT（那是另一个多项式，且初版沿用控制器端 `flash.py`，客户端不实现 Ymodem）。
- [x] `reboot_service.py`：`sudo reboot` + 等待重连。
  - 2026-12-03 完成：`RebootService.reboot_once_and_wait()` 下发一次重启，再在 `timeout_s` 内调用 `DeviceSession.wait_until_ready()` 等待恢复，返回 `RebootOutcome(attempted, ready, waited_s, connection_dropped, reason)`。
  - **不用命令退出码判断**：设备重启必然断开 SSH，`sudo reboot` 往往拿不到返回码。`EOFError`/`OSError`/`TimeoutError`/`ConnectionError` 一律视为"预期内的连接中断"，继续等待；真正的判据只有"能否重新连上"。旧项目 `firmware.py:428-447` 无论结果都置 `reboot_result=True` 且**完全没有等待**，这两点都不移植。
  - **不重试重启**：每次调用只下发一次；等待失败即返回 `ready=False`，由编排层记录设备状态。
  - **取消边界**：只在重启命令下发**之前**检查取消标志。命令一旦发出，中断客户端不会让设备更快恢复，反而可能留下无法确认的状态。等待结束后由编排层按 `UPGRADE_FLOW.md §4` 决定是否放弃后续模块。
  - **异常不吞**：只有连接类异常被当作"尚未就绪"；`ValueError` 之类的真实缺陷照常抛出。
  - **已知限制（写入 docstring）**：若 `sudo reboot` 因权限/密码失败且会话仍然存活，`wait_until_ready()` 可能立即返回 True，本层无法区分"重启很快"和"从未重启"。真正的检测依赖 Phase 2 会话实现：`reboot()` 必须让会话失效，`wait_until_ready()` 必须新建连接。不使用日志字符串匹配去猜。
  - 新增 `infrastructure/network/reconnect.py`：`wait_until_ready(probes, ...)` 提供 `ARCHITECTURE.md §9` 所需的有序轮询骨架（前一项不通过不检查后一项；任一失败下一轮从第一项重来；有时限与次数上限；可取消），`tcp_port_open()` 提供 TCP 22 探测。SSH/18333/SDK 探测由 Phase 2 会话注入，Application 层不碰 socket/paramiko/SDK。
  - 新增 `tests/unit/test_reboot_service.py`（19 例）与 `tests/unit/test_reconnect.py`（22 例），全部使用假会话、虚拟时钟与本地临时端口。**未在真机重启控制器**。
- [x] 单元测试：旧项目已知缺陷（回滚拼成单命令、`json.loads(encoding=)`、无超时）各有回归用例。
  - 2026-12-03 完成：新增 `tests/unit/test_legacy_defect_regressions.py`（19 例），用 **AST 静态扫描 + 行为断言**双管，把 `REUSE_MAP.md §12` 的清单变成可执行检查，而不是靠人工 grep。
  - 覆盖的缺陷（每条都对应旧项目真实行号）：
    - 回滚拼成单命令（`remote_cmd.py:493-497`）：AST 断言 `_rollback` 的 `commands` 是 3 个独立元组元素；行为断言三条命令按 `rm -rf` → `mv` → `chown` 顺序出现，且任何单条命令里不出现第二条的动词。
    - `json.loads(encoding=)`（`remote_cmd.py:145,155`、`parse.py:299`）：AST 扫描所有 `json.loads/load` 调用不含 `encoding` 关键字；并检查实参是已解码文本。
    - 无超时（`ssh.py:212`）：AST 扫描全部 `execute_command` / `upload_file` / `execute` / `upload` 调用必须带 `timeout_s`；`scripts/` 下的 `subprocess.run/Popen/call` 必须带 `timeout`（`check.py` 例外，由 CI 超时控制）。
    - 框架耦合：`GLOBAL` / `gen.coroutine` / `report_que` / `distutils` 不得出现在代码标识符、导入、装饰器中（注释与 docstring 的说明性提及允许）。
    - `known_hosts` 删除（`ssh.py:162-164`）：AST 检查 `remove/unlink/rmtree` 的实参不含 `known_hosts`；行为检查默认 `RejectPolicy`、仅显式开启才 `AutoAddPolicy`。
    - 硬编码密码（`ssh.py:121`）：**2026-12-04 负责人决策改为固定密码**，集中放在 `infrastructure/ssh/credentials.py`。守卫改为：只有该模块的两个 `*_PASSWORD` 常量允许字面量；其它源码出现密码字面量、或任何 `password=` 关键字实参都失败；另有测试确认密码值未被复制到其它源码。
    - `echo '<脚本>' > file`（`firmware.py:306`、`remote_cmd.py:458`）：AST 检查字符串常量（排除 docstring）不含 `echo '` + `>` 组合；行为检查脚本经 `upload_file` 上传。
  - **守卫有效性已验证**：临时向源码注入 5 类违规（`GLOBAL` 单例、`distutils` 导入、无超时远程调用、`json.loads(encoding=)`、回滚缺逗号），守卫测试全部失败；还原后全部通过。
  - 期间修正了自己写出的一处测试缺陷：早期版本用 `Path(".")` 做 Studio 安装，测试在仓库根目录落下 `xarmstudio-aarch64-2.8.2.tar.gz`；已改为 `tmp_path` 并清理了残留文件。
  - 另修正测试内 `sys.path.insert` + 相对导入的 hack，改为 `from tests.unit.test_studio_installer import ...`。

验收（2026-12-03）：

- `REUSE_MAP.md §12` 检查清单已逐项打勾；唯一未勾项是"实机采样 DG1000"，属硬件待办，非代码缺口。
- `tests/unit/test_legacy_defect_regressions.py` 用 AST 扫描替代人工 grep，把 `GLOBAL`、`gen.coroutine`、`report_que`、硬编码密码、`known_hosts` 删除、`json.loads(encoding=)`、无超时、`echo` 写脚本、回滚缺逗号全部固化为可执行断言（19 例）。
- 守卫有效性用 5 类源码注入实验验证：全部失败（`CAUGHT`），还原后全部通过。
- `python scripts/check.py` → `452 passed`，ruff/format/mypy 全部通过。
- Phase 1.5 全部 9 个代码项完成；`xarm_controller/identity.py` 此前一直未勾选，本轮复核确认实现（`devices/xarm_controller/identity.py` + `domain/policies/identity.py`）与测试（9 例）均已存在。

## Phase 2：设备接入与前置检查

- [x] 实现 SDK 适配器（Phase 1.5 已完成：`devices/sdk/adapter.py`，13 例）。
- [x] 实现 SSH/SFTP 适配器（Phase 1.5 已完成：`infrastructure/ssh/paramiko_transport.py` + `command.py`，20 例）。
- [x] 实现设备身份、SN、架构读取。
  - 身份与 SN：Phase 1.5 已完成（`devices/xarm_controller/identity.py` + `domain/policies/identity.py`，9 例）。
  - **架构（2026-12-03 新增）**：`devices/xarm_controller/architecture.py`。主依据 SSH `uname -m`；`aarch64`/`arm64`/`armv8l` → ARM，`x86_64`/`amd64` → x86，其余输出（含 `armv7l`）直接抛 `DeviceReadError`，不猜测。旧项目没有 `uname` 调用，它用 18330 端口是否响应**同时**判定架构和密码（`ssh.py:85-109`），本模块把两件事拆开。
  - **18330 交叉校验是单向的**：有响应 = 新固件 = ARM 控制器，若此时 `uname -m` 报 x86_64 则阻断；但**无响应不能反推为 x86**（老固件的 ARM 控制器同样没有该服务）。测试覆盖了这两种方向。
  - `ensure_supported_architecture()` 显式拒绝 x86：初版只实现 ARM 路径。新增 `tests/unit/test_xarm_controller_architecture.py`（23 例）。
- [x] 实现版本解析和 major 策略（Phase 1.5 已完成：`domain/models/version.py`、`domain/policies/version_policy.py`、`upgrades/drivers/package_rules.py`）。
- [x] 实现 PackageResolver 与包校验。
  - 2026-12-03 完成：新增 `upgrades/resolver.py`（`PackageResolver` / `ResolvedPackage`）、`upgrades/firmware/package.py`（固件包结构校验）。此前散落三处的选包入口收敛为一个类：驱动板复用 `find_unique_board_package`，固件/Studio 补上**内容校验**（此前只有文件名匹配）。
  - **解析顺序**：目标版本可解析 → 目录存在 → 包唯一匹配（零个/多个都拒绝）→ 可读非空 → 内容与设备/版本一致 → 计算 SHA256 与大小。任一失败立即抛异常，不做部分成功。
  - **固件包校验**（移植 `robot_test_cmd.py:64-98`）：必须含 `xarmcontroller/` 目录、`xarmcontroller/version.txt`，以及该机型的控制器二进制三选一（`xarm{axis}-type{type}-controller` → `xarm{axis}-controller` → `xArmController`，顺序与安装脚本判定一致）。`version.txt` 实测形如 `v2.8.2`，只剥离单个 `v` 前缀后严格解析，不做"取前三个数字"的修补。
  - **与旧代码的三处差异**：① 旧代码在 `device_type` 缺失时按 `robot_type` 字符串猜（`xArm5`→5、`Lite6`→9、`850`→12）→ 改为缺失即拒绝；② 旧代码 `tarfile.open(path,'r')` 只支持未压缩 tar → 改用 `r:*` 与 `tar -xhf` 行为一致；③ 旧代码**不校验包内版本** → 新增 `version.txt` 与目标版本比对，能发现"同名不同内容"。
  - **预检接入**：`PreflightService.validate_local_resources()` 现在对固件/Studio 做内容校验（本地可判定，与设备无关）；驱动板包需要机型/控制器 SN/当前版本，留到设备连接后的 `PackageResolver`。校验通过**不产生警告**——正常结果不该混进 warnings。
  - 新增 `tests/unit/test_package_resolver.py`（24 例），含 3 例读取仓库真实固件/Studio 包的结构校验。真实包验证：固件 19,476,480 B、Studio 171,549,861 B、四类驱动 BIN 全部解析成功。
  - **修正一个错误结论**：本轮复核发现此前记录的"电源 BIN 与生产原件不一致"**不成立**——四类驱动 BIN 全部与生产原件同哈希。已在 `docs/protocol-confirmation.md §8.6`、`docs/TASKS.md`、`CHANGELOG.md` 保留更正记录。
  - **测试夹具修正**：`tests/support.py` 的固件/Studio 包原先只写 `b"x"`，预检开始校验内容后失败。改为生成结构完整的真实格式包；这不是代码 bug，是夹具偷懒。
- [x] 实现设备锁协议。
  - 2026-12-03 完成：`devices/lock.py`。`LockRecord` 记录 `pid` / `started_at` / `client_id` / `task_id`；`evaluate_lock()` 是纯函数，按"锁不存在 → 可获取 / 内容不可解析 → 拒绝 / 持有进程存活 → 拒绝 / 持有进程已退出 → `STALE` 不自动清除"四态判定。
  - **四处保守决定**：① 内容损坏时拒绝而不删（无法识别持有者时删除等于替别人做决定）；② `STALE` 也抛 `DeviceBusyError`，清锁需要人工确认设备状态；③ `release()` 比对 PID 与任务 ID，锁被他人接管时拒绝删除；④ 判定 `UNREADABLE` 时不调用 `is_pid_alive`，避免对未知内容做任何探测。
  - **锁内容经 SFTP 上传**（注入的 `write_text` 回调），不用 `printf '%s' '<json>' > file`——初始版本我确实这么写了，`client_id` 含单引号就会破坏命令，属 AGENTS.md 第 17 条禁止的同类写法，已改。先写 `.tmp` 再 `mv`，中途断开不会留下半截 JSON 被误当"锁不存在"。
  - 新增 `tests/unit/test_device_lock.py`（31 例），含"锁内容含 `'; rm -rf /` 时命令里不出现该内容"的回归用例。
- [x] 实现 `PreflightService.build_plan()`（原为 `UpgradeNotImplementedError` 占位）。
  - 2026-12-03 完成：`application/preflight_service.py`。流程：连接 → 读架构（只接受 aarch64）→ 读身份（校验架构/IP 与会话一致）→ 读六类版本 → 按固定顺序逐模块判定 → 解析唯一包 → 汇总 `requires_reboot`。
  - **旧项目没有"计划"这一层**：它由 UI 勾选直接驱动六个独立分支（`robot_test_cmd.py:240-337`、`894-932`），从未生成可审查的计划对象。因此 `build_plan` 是**重写**，不是移植；但每一步的判定依据都落在已移植的模块上（`assess_version`、`PackageResolver`、`canonical_order`）。
  - **目标版本只来自配置**（`request.config.target_for`），不从包名反推。包名只能用来查找包，不能定义"目标"。
  - **模块顺序在计划层重新 `canonical_order` 一次**，不信任上游：`AppConfig` 是公开模型，调用方可能绕过配置加载器直接构造它。测试覆盖"直接构造逆序 items"与"直接构造重复 items"两条路径。
  - **Servo 逐轴判定**：轴数由 `device.axis_count` 决定，`versions.servo` 长度不符即阻断（`*.*.*` 不代表"该轴不存在"）。任一轴跨 major 即阻断；只有**所有轴**都等于目标才 SKIPPED。轴版本不一致时 `current_version` 保持 `None`，避免报告里出现"整个模块是一个版本"的假象；逐轴值放在新增的 `UpgradeItem.axis_versions`。
  - **已达标模块不解析包**：SKIPPED 的模块不为它计算 171 MB Studio 包的 SHA256。
  - **正常结果不写 warnings**：包结构信息（"包里有 3 个成员"、"选中哪个控制器二进制"）放进新增的 `UpgradePlan.notes`。把正常信息混进 warnings 会训练操作员忽略真正的警告。
  - **不获取设备锁**：锁保护写操作阶段，计划阶段只读。
  - 新增 `tests/mocks/device_session.py`（`ReadOnlyDeviceSession`）：所有写操作（上传/命令/重启/加锁）立即 `AssertionError`，把"不执行写操作"变成可执行断言而非人工检查。
  - 新增 `tests/unit/test_build_plan.py`（25 例）。

验收记录（2026-12-03）：

- Phase 2 全部 6 个条目完成，验收项"可对 Mock 设备生成完整 UpgradePlan，不执行写操作"达成：
  `test_plan_building_performs_reads_only` 断言会话调用序列恰为
  `connect → read_architecture → read_identity → read_versions`，任何写调用都会让替身直接抛错。
- `python scripts/check.py` → `555 passed`，ruff/format/mypy 全部通过。
- 本次仍未连接真实设备，未执行任何写操作。

**范围提示（未列为 Phase 2 条目）**：`DeviceSession` 目前只有协议与 Mock 替身，尚无连接 SSH/SDK 的具体实现（`devices/device_factory.py` 仍是 `PendingDeviceFactory`）。它不属于 Phase 2 的验收范围，但是 Phase 3/5 的前置：`DeviceUpgradeRunner`、`UpgradeOrchestrator`、`VerificationService` 都要求一个真实会话。建议作为 Phase 3 的第一项处理。

## Phase 2.5：真实设备会话（Phase 3 前置）

- [x] 实现 `XArmControllerSession` 与 `XArmControllerFactory`。
  - 2026-12-04 完成：`devices/xarm_controller/session.py`（`XArmControllerSession` + `SessionOptions`）与 `devices/device_factory.py`（`XArmControllerFactory`、`default_client_id`）。`api.py` 已从 `PendingDeviceFactory` 切到 `XArmControllerFactory`。
  - **会话是唯一接缝**：Application 只看到 `DeviceSession` 协议；paramiko、socket、xArm SDK 全部封在 `devices/` 与 `infrastructure/` 内。
  - **每台设备一个独立会话**。旧项目用全局单例 `XArmAPI(do_not_open=True, ...)`（`gl.py:51`），且**从未调用 `xarm.connect()`**——连接代码在 `robot_handler.py:424-457` 被整段注释。新项目从零建立：先 SSH，再 `XArmAPI(ip).connect()`。
  - **架构先读一次再读身份**：`read_architecture()` 执行 `uname -m`（不依赖 18330 探测判定架构），结果缓存后传给身份读取；身份快照的架构与之不符即阻断。18330 探测只用于单向交叉校验（有响应 + x86 = 矛盾）。
  - **`read_versions()` 与 `read_strict_versions()` 分开**：前者 Studio 失败只记 warning（计划阶段用），后者任何失败都抛（重启后复检用）。`DeviceSession` 协议已补上后者。
  - **`reboot()` 让会话失效**：下发 `sudo reboot` 后清空 SDK/SSH/缓存，使 `RebootService` 能区分"重启很快"与"从未重启"。命令退出码不参与判断，连接类异常属预期。
  - **`wait_until_ready()` 重新连接**：按 `ARCHITECTURE.md §9` 轮询 TCP 22 → SSH `true` → 18333 → SDK；成功后调用 `connect()` 重建会话。探测只读，不发送写命令。
  - **未实机验证**：未连接任何真实设备。只验证了"各适配器被正确串起来"，不证明 SDK `connect()`、逐轴读取、Studio WebSocket 在目标硬件上的实际行为。

- [x] 修正设备锁的 PID 语义（已在实现会话时发现并修复）。
  - **问题**：`UpgradeLock` 原按 `is_pid_alive(pid)` 判定，但本工具运行在操作员电脑上，设备上没有对应进程。若锁记录"设备侧 PID"，本机无从核实；若记录"本机 PID"，则跨机器时无法判断。
  - **2026-12-04 决定（用户确认）**：锁记录**本机 PID + `client_id`**。`LockState` 新增 `FOREIGN`：锁由其他 `client_id` 写入时一律阻断，不做任何 PID 存活判断（跨机器的 PID 不可信），附 `client_id` 供人工核对。
  - `release()` 现在比对 `pid` + `task_id` + `client_id` 三项——不同机器上 PID 可能恰好相同，只比对 PID 会误删别人的锁。
  - **暂存文件改放 `/tmp`**：`/run` 属 root，SFTP 以 `uf` 身份写不进去；原实现写 `/run/xarm_upgrade.lock.tmp` 在真机上必然失败。
  - **`reboot()` 先释放锁**：重启会丢弃会话状态，不先释放就会在设备上留下永久死锁，下次升级被 `STALE` 阻断。释放失败不阻止重启，但记入 `session.lock_release_error` 供编排层上报。
  - 新增/更新测试：`tests/unit/test_device_session.py`（36 例）、`tests/unit/test_device_factory.py`（10 例）；`tests/unit/test_device_lock.py` 相应更新。

验收记录（2026-12-04）：

- `python scripts/check.py` → `601 passed`，ruff/format/mypy 全部通过。
- **仍未连接真实设备**，未执行任何写操作。`connect()`/`read_*`/`reboot()` 的真实行为待首次实机只读联调确认。

## Phase 3：非驱动模块

- [x] Firmware 安装器。
  - 安装逻辑 Phase 1.5 已完成（`upgrades/firmware/installer.py`，12 例 + 2 例 dry-run）。
  - **2026-12-04 完成接口接线**：`FirmwareUpgrader` 从 `NotPortedUpgrader` 改为实现 `BaseUpgrader`，把会话转交给注入的 `FirmwareInstaller`。此前 `BaseUpgrader.install(context, package)` **不接收设备会话**，升级器无法做任何远端操作，编排层只能绕过接口直接调用 `XxxInstaller`——"所有升级模块实现统一接口"（`ARCHITECTURE.md §6`）名存实亡。
  - **接口签名变更**：`BaseUpgrader.install(device, context, package)`。同时**移除** `read_current_version()` 与 `resolve_package()`：版本读取与选包已由 `PreflightService.build_plan()` 统一完成（Phase 2），每个升级器再读一遍会产生两个版本来源，等于留一条绕开计划的隐路径。
  - 升级器额外承担的唯一责任是**不重启控制器**（重启由编排层在全部模块成功后执行一次）。有测试用"访问 `reboot` 即抛错"的替身验证这一点。
  - 新增 `tests/unit/test_firmware_upgrader.py`（6 例）。
- [x] Studio 安装器、备份与回滚。
  - 安装/备份/回滚 Phase 1.5 已完成（`upgrades/studio/installer.py`，23 例，含旧项目回滚缺逗号等缺陷回归）。
  - **2026-12-04 完成接口接线**：`StudioUpgrader` 改为 `BaseUpgrader` 实现，转交 `StudioInstaller`。
  - 有测试确认安装阶段**不调用** `cleanup_backup()`：`software-bak` 只能在重启复检通过后清理，提前删掉就失去唯一回滚点。
  - 新增 `tests/unit/test_studio_upgrader.py`（5 例）。
- [ ] 安装脚本结果检查。
  - 现状：固件靠脚本退出码（非零即失败），Studio 靠退出码 + 关键文件大小比对 + `release_config.json` 写回校验。两者都已检查结果，但**都未在真机执行过**。
  - 待补：真机维护窗口验证 `/bin/sh`、`sudo`、`chmod`、现有软链状态；以及固件安装后 `xArmX3-controler` 运行文件的软链/拷贝分支实际走哪一条。

验收：模拟成功/失败/回滚；目标控制器实机验证通过后才进入发布分支。

验收记录（2026-12-04，接口接线部分）：

- `python scripts/check.py` → `612 passed`，ruff/format/mypy 全部通过。
- 已接线：Firmware、Studio。未接线（继续显式抛 `NOT_IMPLEMENTED`）：Servo、End IO、Safe、PWR——它们属于 Phase 4。
- **未在真机执行任何安装。** 所有测试使用假会话；`test_rehearse_install_script.py` 与 `test_studio_script_rehearsal.py` 在本机沙箱内预演脚本，不连接设备。

## Phase 4：驱动烧写

- [x] 控制器端工具上传和执行封装（Phase 1.5 已移植调用契约，此处补异常路径）。
  - Phase 1.5 已完成 `upgrades/drivers/flash_tool.py`（`ControllerFlashTool` / `FlashSession` / `BoardFlashResult`，36 例）。
  - **2026-12-04 修正一处重复上传**：`flash()` 原先对每个 `BoardRequest` 都调用一次 `_upload_bin`，而 7 个关节共用同一个 `uf_servo_app.bin`，等于把同一文件上传 7 次。现按远端名去重（仍逐板执行 `flash.py`，只是 BIN 只传一次）。新增 3 条测试锁定。
- [x] 串口驱动切换适配（命令来自 `flash.py` 阅读结果）。
  - **决定：不在客户端实现驱动切换**。已通读 `tools/arm_tool.tar.gz` 内 `flash.py:104-127`：每次调用都会内联执行 `kill -9 xArmX3-controler` → `kill -9 UserProgramServer` → `rmmod amba-pl011` → `insmod <内核匹配的 .ko>` → `chmod 0666 /dev/ttyAMA{1..4}`。
  - 客户端只负责调用，不复制这些命令：复制会让两处实现分叉，而归档内那份是生产验证过的。`DRIVER_FLASH.md §9.1` 已确认初版按此执行。
- [x] Boot 私有协议实现（仅当决定不沿用控制器端 `flash.py` 时才做；常量见 DRIVER_FLASH §0）。
  - **决定：不实现**。控制器端 `flash.py` 已包含 Boot 进入与 Ymodem 传输；客户端实现一份等价逻辑既无验证来源，又会与归档版本漂移。客户端只解析其输出判据。
- [x] Ymodem 传输与结果判定（同上）。
  - **决定：不实现传输**，只做结果判定：`ALL_SUCCEED_FLAG:T` **且** 退出码 0 **且** 无 `SINGLE_SUCCEED_FLAG` 失败项（Phase 1.5 已实现并有 36 例测试）。
  - 已记录的关键事实：`flash.py` 的 `__main__` **没有** `sys.exit(succeed)`（`flash.py:196-215`），烧写失败时退出码仍是 0。退出码只能拦住解释器崩溃，不能证明成功。
- [x] Servo 逐轴执行。
  - **2026-12-04 完成**：`upgrades/drivers/servo/upgrader.py`。板号 `1..axis_count`，顺序即执行顺序，逐板调用一次 `flash.py`（同一时间只有一个轴在烧写，AGENTS.md 规则 6）。任一轴失败立即停止。
  - 轴数取自 `context.device.axis_count`（设备实时读取），不从配置或机型推断。
- [x] End IO / Safe / PWR 板卡适配。
  - **2026-12-04 完成**：`end_io/upgrader.py`（板号 9）、`safe/upgrader.py`（10）、`pwr/upgrader.py`（11），共用 `upgrader_base.py` 的 `DriverUpgrader`。
  - 只有 End IO 传 `io_version`（Boot ID 判定用）；版本不可解析时 `ControllerFlashTool` 拒绝烧写，不填默认值去猜。
  - **按模块分开调用 `flash()`**：每个模块一次独立会话（重新上传/解压工具）。理由：`flash.py` 每次调用都做一次驱动切换；把四类板合并成一次会话会让所有板卡在同一次切换后连续烧写，失败时无法区分是哪块板造成的。分开后失败边界与报告边界一致。
  - 报告：成功时 `requires_reboot_verification=True`；失败时保留板号、失败步骤、错误码、输出尾部，并追加"需人工检查"说明（现场可能停在"驱动已切换、服务已停止"）。
- [ ] 异常与取消恢复策略。
  - 现状：失败即停止当前设备、不恢复驱动/服务、不自动重启、不重试（`flash_retry=0`）。
  - 待补：Ctrl+C 在烧写过程中的安全边界——`flash.py` 在远端运行，客户端中断不会停止它；这一项与 Phase 5 的取消策略一起做。
  - 平台恢复流程仍未提供（`TASKS.md` Phase 0 遗留项）。

验收：协议模拟测试、故障注入和目标硬件测试全部通过。

验收记录（2026-12-04，接口接线部分）：

- `python scripts/check.py` → `636 passed`，ruff/format/mypy 全部通过。
- 六个模块的升级器全部接线完成，注册表里不再有任何 `NotPortedUpgrader`。
- 新增 `tests/unit/test_driver_upgraders.py`（22 例）与 `tests/unit/test_flash_tool.py` 的 3 条去重测试。
- **未在真机执行任何烧写。** 全部使用假会话；`flash.py` 的行为来自静态阅读归档源码。
- **故障注入与目标硬件测试未完成**，因此本 Phase 的验收标准尚未全部达成。

## Phase 5：编排与复检

- [x] 完成固定顺序编排。
  - **2026-12-04 完成**：`DeviceUpgradeRunner.run(session, request, plan, cancellation=...)` 按 `UpgradePlan.items` 的顺序逐模块执行；runner **不读配置、不排序**，顺序只来自计划（计划层已用 `canonical_order` 规范化）。
  - 返回 `DeviceUpgradeRun`（`modules` + `failure`），失败**不抛异常**：调用方需要知道是哪个模块失败，异常里没有这个信息。`UpgradeCancelled` 单独处理——模块记 `STOPPED`，不是 `FAILED`，否则批次汇总会把 Ctrl+C 算成设备故障。
  - `ModuleInstallError` 保留底层错误码（`FLASH_PROTOCOL_FAILED` / `FIRMWARE_INSTALL_FAILED` 等），不压成通用码，批次汇总才能区分失败类型。为此 `UpgradeError.code` 从 `ClassVar` 改为可实例覆盖。
  - 新增 `UpgradePlan.versions`：安装阶段需要的版本快照随计划传入，安装时**不重新读设备**，避免出现第二个版本来源。
  - 新增 `tests/unit/test_device_upgrade_runner.py`（18 例）：顺序、跳过、首个失败即停、错误码保留、异常转报告、取消边界、上下文来源、注册表完整性。
- [x] 完成失败隔离和批次串行（客户已确认：单台失败不阻断后续 IP；下一台重新建会话，见 `UPGRADE_FLOW.md §5`）。
  - **2026-12-04 完成**：`BatchManager.run(request, cancellation=...)` 按输入顺序逐台处理；每台 `factory.open()` 新会话，`finally` 关闭。
  - 单台失败/阻断/停止只影响该设备，下一台继续；下一台重新建会话、重新识别、重新读版本（AGENTS.md 规则 11）。会话关闭失败（如锁释放失败）只记批次警告，不推翻设备结果。
  - 新增 `BatchResult.cancelled`：取消时未尝试的 IP 不在 `devices` 里，若只看"所有设备都成功"会把取消误判为成功；`succeeded` 现在要求 `not cancelled`。
  - 新增 `tests/unit/test_batch_manager.py`（14 例）。
- [x] 完成单次控制器整机重启。
  - **2026-12-04 完成**：`UpgradeOrchestrator.upgrade_device()` 在全部启用模块安装成功后才调用一次 `RebootService.reboot_once_and_wait()`；失败、阻断、取消路径**不重启**（AGENTS.md 规则 7/8）。
  - 设备锁只在计划构建成功后、进入写操作前获取；全部跳过时不获取、不重启。
  - 新增 `tests/unit/test_upgrade_orchestrator.py`（17 例）。
- [x] 完成重启后六类版本复检。
  - **2026-12-04 完成**：`VerificationService.verify()` 在重启后会话上重新读取；使用规则见 `UPGRADE_FLOW.md §9`。
  - 启用且需要升级的模块必须等于目标；正常跳过的模块也必须仍在目标（变化即失败）；禁用模块只记录。Servo 逐轴比对，任一轴不符即失败并指出轴号。
  - Studio 启用时用 `read_strict_versions()`（Studio 读不到不能当成"无需升级"）；Studio 禁用时用 `read_versions()`，避免禁用模块的读取失败拖垮设备。
  - 复检通过后调用模块的 `cleanup_after_verification()` 清理 Studio `software-bak`；清理失败只记警告，不把已复检通过的设备判为失败。
  - 新增 `tests/unit/test_verification_service.py`（17 例）。
- [x] 完成 Ctrl+C 安全取消。
  - **2026-12-04 完成**：CLI 安装 SIGINT 处理器，取消只设置令牌；`CancellationToken.raise_if_cancelled()` 只在模块边界、获取锁前、重启下发前检查。
  - 烧写中的远端 `flash.py` 不会被客户端中断；当前模块执行完毕后，下一个边界停止。取消后不重启、不开始后续 IP，设备记 `STOPPED`。
  - `run_upgrade(..., cancellation=...)` 新增可选参数（向后兼容的 API 增量）。
  - 新增 `tests/unit/test_cancellation_service.py`（4 例）与 CLI 的 SIGINT 集成测试。
- [x] 完成批次和单设备结果汇总。
  - **2026-12-04 完成**：`DeviceUpgradeResult.modules` 覆盖计划中每个模块；失败后未执行的模块记 `PENDING` 并注明原因。
  - `ResultService` 增加 `success_device` / `no_upgrade_device` / `device_for_error`，失败/停止/阻断都带模块明细。
  - CLI 输出批次计数、取消说明、每台设备状态与逐模块状态/复检版本/错误码、批次警告。

验收：全流程测试覆盖成功、失败、中断、跳过和重跑。

验收记录（2026-12-04，编排部分）：

- `python scripts/check.py` → `702 passed`，ruff/format/mypy 全部通过。
- **未在真机执行任何升级、重启或复检。** 全部使用替身会话与服务；`VerificationService` 的读取入口与判定规则来自 `UPGRADE_FLOW.md §9`。
- 故障注入与目标硬件测试仍未完成。
- 重跑语义：每次 `run_upgrade` 都新建会话并重新构建设备状态，不存在"续跑"路径。

## Phase 6：交付

- [ ] README 安全提示和操作手册。
- [ ] 配置模板、IP 模板、包目录示例。
- [ ] 客户环境安装说明。
- [ ] 测试报告、已验证设备矩阵和已知限制。
- [ ] 版本发布与回滚说明。
