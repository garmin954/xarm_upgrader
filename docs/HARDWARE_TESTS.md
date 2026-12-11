# HARDWARE_TESTS.md — 真机核验执行表

> 本文件只记录**真机**核验项。Mock、单元测试、脚本沙箱预演只能证明"代码按预期串联"，不能替代本文件的任何一项。
> 状态约定：`[ ]` 未执行 / `[~]` 已执行但有未通过项 / `[x]` 通过 / `[!]` 阻塞（缺条件或平台资料）。
>
> **支持矩阵（2026-12-10）**：需求方确认 XF1305 / XI1305 / XS1305 + DG1000
> 均已完成真机验收，三者升为正式支持组合。仓库已有 XS1305 / XI1305 的真机记录；
> XF1305 的验收结论由需求方确认，详细记录待补入本文件。

## 0. 安全前置

执行 L1 及以上任何项目前，必须同时满足：

1. 维护窗口已批准；
2. 机械臂处于安全姿态，急停**已释放**，但升级期间不得使能运动；
3. 现场无其它工具或人员操作同一控制器；
4. 失败恢复流程已确认：失败即停，操作员手动重启控制器恢复驱动/服务，仍不行再硬重启（`docs/DRIVER_FLASH.md §9.2`）；
5. 已记录设备型号、SN、控制器 SN、当前六类版本；
6. 已明确本次是升级、降级还是同版本跳过。

L0 只读项可在上述 1–4 之外的普通调试环境执行，但**不得**调用任何写接口。

## 1. 已完成的真机只读采样（作为基线）

| 项 | 结果 | 设备 |
|---|---|---|
| 基本身份 | SN `XS130308B22L06`、`axis=7`、`device_type=7` | XS1303 + DG1000，2026-12-02 |
| 版本 | 固件 `2.7.110`、电源 `5.6.11`、安全 `5.6.15` | 同上 |
| 架构/固件服务 | `uname -m` = aarch64；18330 返回 128 bytes | 同上 |
| `.ko` 预置 | 路径存在、`vermagic` 匹配，**未加载验证** | 同上 |
| 关节/末端版本 | 急停 IO 触发，返回 `(10, '*.*.*')`，无效 | 同上 |
| L0 H1–H5（2026-12-04） | 新固件密码分支、架构、XS1305 身份、六类版本、真实包 `build_plan` 均通过 | XS1305 + DG1000 |
| 2026-12-04 复采（192.168.1.76） | SN `XS130510D43A04`、XS1305、DG1000（`DG100022050L01`）、固件 `2.8.2`、axis=7、device_type=7；六类版本全部可读且已达目标 | 该 IP 已由 XS1303 换为 XS1305 |
| H6 设备锁（2026-12-04） | `/run` 加锁/释放、HELD/FOREIGN/STALE/UNREADABLE 阻断、`/tmp` 暂存清理全部通过 | XS1305 + DG1000 |
| H7 固件安装（2026-12-04） | 2.8.2 → 2.7.1 安装、脚本退出码 0、重启后 SDK 报告 2.7.1、六类版本可读（人工使能后） | XS1305 + DG1000 |
| H12 全部跳过（2026-12-04） | 计划六项全 `SKIPPED`、`NO_UPGRADE_REQUIRED`、`boot_id` 不变、锁不存在、零写操作 | XS1305 + DG1000 |
| H18 单轴烧写（2026-12-04） | axis 1 `5.0.19 → 5.0.18` 通过；axis 2..7 保持 `5.0.19`；设备为混合 servo 版本 | XS1305 + DG1000 |
| H18 全轴烧写（2026-12-04） | 7 轴 `5.0.18 → 5.0.19` 全部烧写成功，控制器重启；自动复检因使能时机失败（code 10），人工复检 7 轴全部 `5.0.19` | XS1305 + DG1000 |

**结论：XS1305 的只读路径已通过 L0；H6–H9、H12 已验证设备锁、固件/Studio
写路径与全部跳过路径；H18 单轴与全轴 7 轴 Servo 烧写均已通过；H19 End IO、
H20 Safe/PWR（PWR 5.5.4 异常后已应急恢复）与 H21 真实输出解析已部分通过；
H11 已于 2026-12-07 用生产 `run_upgrade()` 端到端通过（重启后六类复检，
CO0 由复检服务自动置高）；H44 已验证显式受控的生产预检 CO0 辅助。
H24 已用控制器 `auth.log` 回查
证明失败板只调用一次；H25 已在真机验证板号 8/12 在远端 I/O 前拒绝；
L3 已开始，H26 上传中断、H27 命令执行中断、H28 重启等待中断、H29 磁盘
不足注入与 H30 坏包本地预检均已通过；H30 的 SHA 防篡改按生产工具行为
不实现（SHA256 仅报告留痕）；驱动切换与烧写失败恢复（H22、H23）仍未
验证。**

---

## L0 只读联调

| 编号 | 状态 | 验证内容 | 代码位置 | 前置 | 通过判据 |
|---|---|---|---|---|---|
| H1 | [x] | SSH 认证两条密码分支与 18330 选路 | `devices/xarm_controller/session.py:257` | 新/老固件各一台或可切换密码 | 两种密码都能连；密码来源为 `credentials.py` 的固定值，不读环境变量 |
| H2 | [x] | `uname -m` 与 18330 交叉校验 | `session.py:357` | aarch64 控制器 | 返回 `AARCH64`；矛盾时 `ARCHITECTURE_MISMATCH` |
| H3 | [x] | 身份读取（SN/机型/控制器 SN/轴数/`device_type`） | `session.py:381` | **XS1305 实机** | 字段与铭牌一致；XS1303 必须被代际规则阻断 |
| H4 | [x] | 六类版本读取（含 Studio WebSocket、逐轴） | `session.py:406` | 急停释放、授权使能 | 六项均可解析；`*.*.*` 不当有效值 |
| H5 | [x] | `build_plan()` 只读流程 + 真实包解析 | `application/preflight_service.py:132` | 真实包与 IP | 生成完整计划；日志中无写操作 |
| H6 | [x] | 设备锁：`/run` 加锁/释放、`/tmp` 暂存、冲突、`STALE`、`FOREIGN` | `devices/lock.py`、`session.py:617` | 维护窗口 | 第二个客户端被阻断；锁残留不自动删除 |

H1 已覆盖两代：新固件分支在 XS1305（18330 有响应）通过；老固件分支在 192.168.1.51（18330 无响应）SSH 连接通过。该机是 UF850 + AC8500，不是 DG1000，身份与版本读取按规则阻断，见 §3.2。
H3 的身份读取已在 XS1305 上完成。2026-12-04 的 `192.168.1.76` 已是 XS1305（SN `XS130510D43A04`），不再是 12-02 记录的 XS1303；XS1303 本次未接入网络。XS1303 与 192.168.1.51（UF850 + AC8500）同属非目标组合：前者在身份代际规则阻断，后者在控制盒规则阻断，均不能进入计划或写操作。XS1303 未单独跑，同一门禁规则由单元测试覆盖。

只读脚本：`python scripts/hardware_smoke.py --ip <IP>`（见 §5），覆盖 H1–H5。
H6 会对 `/run` 写锁文件，必须在维护窗口执行。

---

## L1 维护窗口单模块写操作

| 编号 | 状态 | 验证内容 | 代码位置 | 通过判据 |
|---|---|---|---|---|
| H7 | [x] | 固件安装：`/bin/sh`、`sudo`、`chmod`、软链/拷贝分支 | `upgrades/firmware/installer.py:133`、`scripts/hardware_firmware_upgrade.py`（§7） | 脚本退出码 0；重启后 `version_number` 等于目标 |
| H8 | [x] | Studio 离线安装：备份、关键文件大小、`release_config.json` | `upgrades/studio/installer.py:65`、`scripts/hardware_studio_upgrade.py`（§8） | 复检版本等于目标；失败可回滚 |
| H9 | [x] | 复检通过后清理 `software-bak` | `upgrades/studio/installer.py:603` | 备份被删除；清理失败只报警告 |
| H10 | [x] | 单次整机重启 + 重连等待 | `session.py:512`、`session.py:594` | 只重启一次；`reboot_wait_s` 内恢复；未恢复记 `FAILED` |
| H11 | [x] | 重启后六类版本复检 | `application/verification_service.py:29`、`scripts/hardware_post_reboot_verify.py`（§3.36） | 安装项等于目标；跳过项未变；禁用项只记录。2026-12-07 生产 `run_upgrade()` 端到端通过：Studio 2.8.2→2.8.0 安装后重启一次，复检六类全部通过，servo/end_io 由 `VerificationService` 自动置高 CO0 读取（§3.36） |
| H12 | [x] | 全部跳过路径 | `application/upgrade_orchestrator.py:69`、`scripts/hardware_all_skipped.py`（§10） | `NO_UPGRADE_REQUIRED`，不获取锁、不重启 |
| H13 | [x] | Ctrl+C 四个安全边界 | `cli.py`、`application/cancellation_service.py` | 烧写不被强杀；当前模块结束后停止；不重启；记 `STOPPED`。2026-12-07 三轮手动真实 Ctrl+C 全部通过（§3.22） |
| H14 | [~] | 多 IP 串行 + 单台失败继续 | `application/batch_manager.py` | 时间线不重叠；下一台重新建会话、重新读版本。2026-12-07 单台机械臂场景通过：不可达 IP 失败后继续真实设备（§3.23）；两台真实机械臂时间线待补 |
| H15 | [x] | 重跑：重连、重识别、重读版本、重生成计划 | `api.py` | 达到目标的模块跳过；不按旧状态续烧。2026-12-07 连续两次重跑均重新连接/识别/读版本/生成计划，全 `SKIPPED`、退出码 0（§3.24）；H13 部分状态重跑也证明按实时版本跳过 |
| H16 | [x] | 退出码与汇总 | `exit_codes.py`、`cli.py` | 成功/无需升级 `0`；失败/阻断/停止 `1`；配置/资源 `2`。2026-12-07 真机 CLI 覆盖无需升级 0、阻断/失败/停止 1、配置/资源 2（§3.25） |
| H17 | [x] | 真实并发锁冲突 | `devices/lock.py` | 第二个客户端 `DEVICE_BUSY`；不删锁。2026-12-07 两个独立进程实测通过（§3.26） |

H7/H10 已在 2026-12-04 用 XS1305 从 2.8.2 降级到 2.7.1 验证；H11 的自动化复检原先因重启后机械臂未使能而失败，2026-12-07 已由生产 `run_upgrade()` + CO0 复检路径端到端通过，详见 §3.36。

H8 已固化为 `scripts/hardware_studio_upgrade.py`（§8）。2026-12-04 用
`xarmstudio-aarch64-2.8.0.tar.gz` 在 `192.168.1.76` 完成
`2.8.2 → 2.8.0` 同 major 降级安装：备份、安装、关键文件校验全部通过，
重启后 WebSocket 报告 Studio `2.8.0`。自动六类复检因机械臂未使能
（servo `status=3`）失败，脚本退出 `1`；人工使能后
`hardware_smoke.py --strict` 复检通过，Studio `2.8.0`、firmware `2.8.2`、
servo 7×`5.0.19`、end_io `3.1.7`、safe `5.6.15`、pwr `5.6.11`。
H9 已执行：`cleanup_backup()` 返回成功，`software-bak` 已删除。详见 §3.5、§3.6。

H12 已用 `scripts/hardware_all_skipped.py` 在 `192.168.1.76` 验证：六项配置
目标均等于当前版本，计划全部 `SKIPPED`、`requires_reboot=false`；生产批次
返回 `NO_UPGRADE_REQUIRED`，退出码 `0`。批次前后 `boot_id` 不变、锁文件
不存在，只读会话代理没有拦截到任何写入口。详见 §3.8、§10。

---

## L2 驱动板烧写

| 编号 | 状态 | 验证内容 | 代码位置 | 通过判据 |
|---|---|---|---|---|
| H18 | [x] | Servo 逐轴烧写（1..N），同一时间一轴 | `upgrades/drivers/upgraders.py`（ServoUpgrader）、`upgrades/drivers/flash_tool.py:163`、`scripts/hardware_servo_single_axis.py`（§11）、`scripts/hardware_servo_full_upgrade.py`（§12） | 每轴各执行一次；轴号与日志一致；失败即停；**烧写前必须断使能**。单轴 axis 1 `5.0.19→5.0.18` 通过；断使能门禁反例实机通过（§3.15）；全轴以目标 `5.0.19` 完成 7 轴烧写并重启，人工复检 7 轴全部 `5.0.19`（§3.16）。自动复检因使能时机失败，属 H11 范畴 |
| H19 | [~] | End IO 板号 9：Boot ID 1 与 9 | `flash_tool.py`、`DRIVER_FLASH.md §5`、`scripts/hardware_end_io_upgrade.py`（§13） | 新版 3.x → `AA 09` 路径已真机通过（§3.18：`3.1.7 → 3.1.6`，模块 INSTALLED，人工复检版本正确）；V1.x → `AA 01` 待 V1.x 末端板（H40） |
| H20 | [~] | Safe 板 10 / PWR 板 11 | `upgrades/drivers/upgraders.py`（SafeUpgrader / PwrUpgrader）、`upgrades/drivers/board.py`、`scripts/hardware_safe_pwr_upgrade.py`（§14）、`scripts/hardware_pwr_recovery.py`（§15） | Safe `5.6.15 → 5.6.14` 通过并复检；PWR `5.6.11 → 5.5.4` 后控制器 state 5，经应急恢复烧回 `5.6.11`（§3.20、§3.21）。PWR 5.5.4 兼容性问题待平台确认；平台提示 Safe/PWR 驱动应保持次版本一致 |
| H21 | [x] | 真实输出解析（stdout/stderr、`SINGLE_SUCCEED_FLAG`） | `upgrades/drivers/flash_tool.py`、`scripts/hardware_flash_output_probe.py` | 退出码 0 但标记 F 仍判失败。2026-12-07 真机空 servo 列表探针：exit 0 + `ALL_SUCCEED_FLAG:F` → 判失败；归档真实成功输出 T + SINGLE T 判成功（§3.27） |
| H22 | [ ] | 驱动切换：kill → `rmmod` → `insmod` → `chmod` | 归档内 `flash.py`（客户端只调用） | `.ko` 成功加载；服务按预期停止/恢复 |
| H23 | [ ] | 烧写失败后的现场与人工恢复 | `flash_tool.py`、`docs/DRIVER_FLASH.md §9.2` | 2026-12-04 已确认流程：失败即停、不烧剩余关节；操作员手动重启控制器恢复驱动/服务；仍不行则硬重启，最后汇总失败板卡。**流程已确认，失败场景未实际触发** |
| H24 | [x] | `flash_retry=0`：失败不自动重试 | `flash_tool.py`、`config/loader.py`、`domain/models/upgrade.py` | 失败板只调用一次。2026-12-07 回查控制器 `auth.log.1`：2026-12-04 两次全轴失败窗口内，本工具各只下发 1 条 `flash.py` 命令；配置/上下文强制 `flash_retry=0`，失败即 `break`（§3.28） |
| H25 | [x] | 板号 8/12 不在范围 | `flash_tool.py`、`scripts/hardware_board_scope_probe.py` | 请求被拒绝且不执行命令。2026-12-07 真机探针：板 8、板 12、混合 [1,8] 均在 `check_boards` 拒绝，`FLASH_PROTOCOL_FAILED`；远端命令/上传/电机读取均为 0（§3.29） |

H23 的失败恢复流程已于 2026-12-04 确认（失败即停、操作员手动重启控制器、
仍不行再硬重启），不再阻塞写路径；但**不主动注入烧写失败**，失败场景本身
仍未真机触发。

H18 的前置工作已完成：新增 `scripts/hardware_servo_single_axis.py`（§11）
与 `scripts/hardware_servo_full_upgrade.py`（§12）。2026-12-04 单轴 axis 1
烧写通过（§3.10）；全轴两次运行都在第一个选中的轴失败（§3.12、§3.13）。
项目负责人确认根因是**机械臂仍处于使能状态**；生产工具推荐“按急停再松开”，
但本工具在预检阶段要重新读版本，需要的是**可读的断使能状态**：在控制器/
Studio 中断使能、保持 state 0，不要按急停（急停 state 4 会让
`get_servo_version` 返回 code 10）。`ControllerFlashTool` 已在上传任何文件前
读取 SDK rich 上报的电机使能状态，任一轴使能、状态未知或读取失败都拒绝
烧写；同版本轴跳过逻辑已移除。§3.15 反例确认使能时门禁拒绝且零写入；
§3.16 以目标 `5.0.19` 完成 7 轴全轴烧写并重启，人工复检 7 轴全部 `5.0.19`。

---

## L3 故障注入（实验室/专门安全环境）

| 编号 | 状态 | 故障 | 验证点 |
|---|---|---|---|
| H26 | [x] | 上传中网络中断 | 传输失败、不执行安装、不重启。2026-12-07 真机注入：19,476,480 bytes 上传到 4,882,432 bytes 时中断，`TRANSFER_FAILED`；只执行 `check_package`，无 `upload_script`/`run_install`；安装日志未变；测试残包已清理（§3.30） |
| H27 | [x] | 执行命令中网络中断 | 超时、结果可判定。2026-12-07 真机注入：`sleep 30` + 1s 超时 → `RemoteCommandError`（1.04s）；执行 0.5s 后关闭连接 → `RemoteCommandError`“did not return an exit status”（0.50s）；设备随后仍可连接（§3.31） |
| H28 | [x] | 重启等待中网络中断 | 记 `FAILED`，不重复重启。2026-12-07 真机注入：只下发一次 `sudo reboot`；等待阶段注入 `ConnectionError`，`RebootService` 返回 `attempted=true/ready=false`，仅调用 `wait` 一次；设备 3.0s 后关闭 SSH 并自行恢复，journal 只增加 1 次启动（§3.32） |
| H29 | [x] | 控制器磁盘不足 | 上传/解压失败，不进入烧写。2026-12-07 真机注入：真实固件包上传到 `/dev/full`，内核返回 ENOSPC（预检 `dd` 确认）；安装器 `TRANSFER_FAILED`、步骤只有 `check_package`，无 `chmod`/安装脚本/烧写/重启；安装日志未变、锁已释放（§3.33） |
| H30 | [x] | 包损坏 / SHA256 不匹配 | 本地预检阻断，不连接设备。2026-12-07 探针：截断归档 → `RESOURCE_INVALID`，CLI `--check` exit 2，`run_upgrade` 在 `open_calls=0` 时阻断。生产工具无 SHA 防篡改校验，本工具一致：SHA256 仅报告留痕，不拦截结构合法但内容被改动的包（§3.34） |
| H31 | [ ] | 安装脚本返回非零 | 记失败，不重启 |
| H32 | [ ] | Studio 回滚失败 | `STUDIO_ROLLBACK_FAILED`，标记半安装 |
| H33 | [ ] | MCU 未进入 Boot / Ymodem 异常 | 结果判失败，标记人工检查 |
| H34 | [ ] | 控制器断电 | 专门环境；重连后重新识别 |
| H35 | [ ] | 锁进程退出 / PID 复用 / 锁损坏 | `STALE` 不自动删；`UNREADABLE` 阻断 |
| H36 | [ ] | `sudo reboot` 失败或设备不返回 | `FAILED`，不重试重启 |
| H37 | [ ] | 连错 IP / 身份不一致 | `BLOCKED`，零写操作 |
| H38 | [ ] | 烧写报成功但版本未变 | 复检 `FAILED`，不报告成功 |
| H43 | [x] | CO0 置高 + 复检 | `scripts/hardware_co0_enable_probe.py`、`VerificationService` CO0 路径；2026-12-07 真机：置高 CO0 后 servo `5.0.19` ×6 与 end_io `3.1.7` 均可读，无需使能；生产 `VerificationService` 首次读取失败后自动置高 CO0、重试成功并恢复 CO0=0（§3.35） |
| H44 | [x] | 受控生产预检 CO0 | `common.preflight_co0`、`scripts/hardware_preflight_co0.py`（CLI 临时开关 `--allow-preflight-co0` 已于 v2.15 移除）；2026-12-07 真机：显式开启后生产 `build_plan()` 在 `error_code=2`、未使能状态下读取 servo/end_io 并生成完整计划，CO0 恢复 0（§3.38） |
| H46 | [ ] | 用户主动重启 `--reboot` | 校验架构/身份/版本 → 获取设备锁 → 唯一一次 `sudo reboot` → 在 `reboot_wait_s` 内等待 SSH/Studio/SDK 重新可达；单台失败不影响后续 IP；**尚未实机验证** |

---

## L4 型号与环境矩阵

| 编号 | 状态 | 项目 | 说明 |
|---|---|---|---|
| H39 | [~] | XF1305 / XI1305 / XS1305 + DG1000 正式支持组合 | 2026-12-10 需求方确认三者均已完成真机验收并升为正式支持；XS1305/XI1305 记录见 §1/§3，XF1305 详细记录待补入本文件 |
| H40 | [ ] | 末端板 V1.x 与新版各一块 | H19 的前置 |
| H41 | [ ] | x86 路径 | 明确不在初版范围，不验证 |
| H42 | [ ] | 新/老固件代际差异 | 覆盖密码、Studio、端口差异 |

---

## 2. 阻塞项

| 阻塞 | 影响 |
|---|---|
| 失败场景未实际触发 | H23；驱动烧写失败后的恢复步骤已确认但未演练 |
| 驱动烧写未验证 | H22、H23；H18/H19/H20 已部分通过，H21 已用真实输出探针覆盖，H24 已用 `auth.log` 回查，H25 已验证板号拒绝；H23 流程已确认但失败场景未演练 |
| XS1305 完成 L0、H6–H9 | H39 与其余升级写路径 |
| 无 V1.x 末端板 | H19、H40 |

## 3. 逐次执行记录模板

每次真机运行复制一份：

```text
日期 / 执行人：
设备：型号 / 机械臂 SN / 控制器 SN / 固件版本
环境：IP / 网络 / 急停状态 / 授权状态
执行项：H__
命令或操作：
结果：[ ] 通过 [ ] 失败 [ ] 阻断
证据：日志路径 / 截图 / 原始输出
偏差与风险：
后续动作：
```

### 3.1 2026-12-04 L0 只读联调（XS1305）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000 控制盒（SN DG100022050L01）/ 固件 2.8.2
环境：192.168.1.76 / 新固件（18330 有响应）/ 急停已释放、已授权使能（未执行运动）
执行项：H1（新固件分支）、H2、H3、H4、H5
命令或操作：python scripts/hardware_smoke.py --ip 192.168.1.76 --plan（真实升级包）
结果：H1–H5 通过（H1 老固件分支见 §3.2）
证据：smoke 输出；axis=7、device_type=7；firmware 2.8.2、studio 2.8.2、servo 7×5.0.19、end_io 3.1.7、safe 5.6.15、pwr 5.6.11
偏差与风险：2026-12-02 该 IP 记录为 XS1303（SN XS130308B22L06），现已换为 XS1305；XS1303 本次未接入网络。全程未执行写操作
后续动作：H6 起需先申请维护窗口；XS1303 如接入其它 IP，可补一次只读 smoke 归档阻断证据
```

> 2026-12-04 复采（`python scripts/hardware_smoke.py --ip 192.168.1.76 --json`）确认：connect、read_architecture、read_identity、read_versions、read_strict_versions、close 全部通过；六类版本均已达配置目标。这次输出同时更正了 12-02 的机型记录：`.76` 现在是 XS1305，不再是 XS1303。

### 3.2 2026-12-04 老固件 SSH 分支（非目标机型）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：UF850（SN FX851005F54E01）+ AC8500 控制盒（SN AC850003A500FF）/ 固件 2.3.0
环境：192.168.1.51 / 18330 无响应 / error_code=1、state=4（未就绪）
执行项：H1 老固件密码分支
命令或操作：python scripts/hardware_smoke.py --ip 192.168.1.51
结果：connect 通过（legacy 密码）；read_identity 按规则阻断（非 DG1000）；read_versions 因 servo code 1 失败
证据：smoke 输出 + 只读 SDK 采样：axis=6、device_type=12、servo 全 *.*.*、tgpio *.*.*、power/safe 4.6.5/4.6.5
偏差与风险：该机不在支持范围，不能用于验证 DG1000 的身份/版本/升级；上述失败是预期阻断。与 XS1303 相同，非 XF/XI/XS 1305 + DG1000 正式支持组合一律不得进入升级。
后续动作：用真正的老固件 DG1000 补设备级验证；XS1303 本次未接入，如接入其它 IP 可补一次只读 smoke 归档阻断证据
```

### 3.3 2026-12-04 H6 设备锁

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）/ 固件 2.8.2
环境：192.168.1.76 / 维护窗口 / 锁路径 /run/xarm_upgrade.lock
执行项：H6
命令或操作：python scripts/hardware_lock_smoke.py --ip 192.168.1.76 --allow-lock-write
结果：19 项全部通过（17 项锁检查 + connect + close）
证据：
- 初始状态 ABSENT
- acquire 后 HELD，锁记录的 pid/task/client 正确
- /tmp/xarm_upgrade.lock.<pid>.tmp 已被 mv，无暂存残留
- 同一客户端再次 acquire → DEVICE_BUSY（HELD），锁内容未变
- 不同 client_id acquire → DEVICE_BUSY（FOREIGN），锁内容未变
- release 后 ABSENT
- 伪造 STALE（pid=999999）→ STALE，acquire 被阻断，文件未自动删除；人工清理后 ABSENT
- 伪造 FOREIGN → FOREIGN，acquire 被阻断，文件未自动删除；人工清理后 ABSENT
- 伪造损坏 JSON → UNREADABLE，acquire 被阻断，文件未自动删除；人工清理后 ABSENT
偏差与风险：第二个客户端由同一进程内的独立 UpgradeLock 对象模拟（同 PID 存活 / 不同 client_id），未使用第二台主机；锁只约束遵守同一协议的工具，不能阻止第三方或人工操作
后续动作：无
```

### 3.4 2026-12-04 H7 固件安装（2.8.2 → 2.7.1）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 维护窗口 / 只启用 firmware / 目标 2.7.1（同 major 降级）
执行项：H7、H10、H11（部分）
命令或操作：临时配置 items=firmware、firmware_xarm=2.7.1，执行 CLI --ip 192.168.1.76
结果：安装脚本退出码 0；重启后 SDK 报告 2.7.1；boot_id 变化确认真实重启；人工使能后六类版本全部可读
证据：
- 安装日志：controller=xarm7-type7-controller，copy xarmcontroller run file
- /home/uf/xArm/version.txt = v2.7.1；xArmX3-controler 已替换
- 重启前 boot_id 与重启后不同；进程启动时间更新
- 人工使能后：firmware 2.7.1、studio 2.8.2、servo 7×5.0.19、end_io 3.1.7、safe 5.6.15、pwr 5.6.11
偏差与风险：本次三次执行暴露并修复两个真实缺陷：
1) Windows 默认 CRLF 使远端 shebang 变成 /bin/bash^M（exit 126）；已改为 newline="\n" 并补回归测试。
2) reboot() 执行字符串 "sudo reboot" 未走 sudo=True 密码注入，设备实际未重启；且 wait_until_ready() 仅验证可达，无法区分"重启很快"与"从未重启"。已改为 sudo=True，并在重启前后比对内核 boot_id；未变化即判 FALSE。
自动化复检在重启后因机械臂未使能（error_code=2、state=4、servo status=3）失败，人工使能后只读 smoke 通过；H11 记 [~]。
后续动作：复检前需要操作员完成急停释放/授权使能；Studio 与驱动写路径未测
```

> 2026-12-04 固化：新增 `scripts/hardware_firmware_upgrade.py`（§7），把上述流程
> 固化为可复跑脚本。已用 `--preview-only` 在 `192.168.1.76` 复跑：身份为
> XS1305 + DG1000，当前固件 `2.7.1`、配置目标 `2.8.2`，计划状态 `READY`，
> 包解析到 `xarmcontroller-aarch64-2.8.2.tar.gz`，全程零写操作。实际安装需
> `--confirm-version 2.8.2 --allow-firmware-write`。

### 3.5 2026-12-04 H8 Studio 安装（2.8.2 → 2.8.0）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 维护窗口 / 只启用 studio / 目标 2.8.0（同 major 降级）
执行项：H8（安装部分）、H11（部分）
命令或操作：python scripts/hardware_studio_upgrade.py --confirm-version 2.8.0 --allow-studio-write --json
结果：安装成功；重启后 WebSocket 报告 Studio 2.8.0；自动六类复检因机械臂未使能失败，
      人工使能后 smoke 复检通过（Studio 2.8.0、firmware 2.8.2、servo 7×5.0.19、
      end_io 3.1.7、safe 5.6.15、pwr 5.6.11）
证据：
- 预览 READY；目标 2.8.0 唯一匹配 xarmstudio-aarch64-2.8.0.tar.gz（SHA256 50a139e…f7b）；
  包内关键文件 python、xarmcore、xarmdaemon、xarmjedi 齐全且非空
- 安装日志：source_path=/home/uf/.UFACTORY/xarmstudio-aarch64-2.8.0.tar.gz；
  update …/config/release_config.json、…/software、xarm_studio_start.sh
- /home/uf/.UFACTORY/xarm/software mtime 14:18；/home/uf/.UFACTORY/xarm/software-bak 保留
- 重启后 boot_id 变化、uptime 重新计时；read_studio_version = 2.8.0
- 人工使能后 python scripts/hardware_smoke.py --ip 192.168.1.76 --strict：
  connect、read_architecture、read_identity、read_versions、read_strict_versions、close 全部通过
- release_config.json 仍为包内损坏 JSON（缺逗号），安装器没有可用基线，未写回
  version；按设计此步骤只记警告，Studio 版本改由 WebSocket 复检
偏差与风险：
- 自动复检失败只因机械臂未使能（servo status=3、code 10），不是 Studio 安装失败；
  人工使能后 strict smoke 已补齐复检
- 失败回滚路径已由 §3.7 的注入测试单独验证；本次正常安装未触发回滚
- software-bak 在复检通过后由 H9 清理；清理前它是唯一回滚点
- 本次重启同时应用了 12:23 已落盘但尚未重启的固件 2.8.2；安装前运行版本仍是 2.7.1
后续动作：H9 已执行，见 §3.6；Studio 2.8.0 与其它模块均保持可读
```

### 3.6 2026-12-04 H9 清理 software-bak

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 维护窗口 / Studio 2.8.0 已通过 strict smoke 复检
执行项：H9
命令或操作：调用生产 StudioInstaller.cleanup_backup(session, context)
结果：通过
证据：
- cleanup_backup：succeeded=True、exit=0、message=None
- /home/uf/.UFACTORY/xarm/software-bak 不存在
- /home/uf/.UFACTORY/xarm/software 保持 mtime 14:18；xarmcore 106831136 bytes
- read_studio_version = 2.8.0
偏差与风险：
- 本次不是由编排自动调用：H8 的自动复检因机械臂未使能失败，编排按设计保留了
  备份；人工使能并确认 Studio 2.8.0 后，再单独调用生产 cleanup_backup() 完成 H9
- 删除备份后不再保留 Studio 2.8.2 回滚点；如需回滚必须重新提供 2.8.2 包
后续动作：无
```

### 3.7 2026-12-04 H8 失败回滚注入（Studio 2.8.0 → 2.8.2 预期失败）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 维护窗口 / 只启用 studio / 当前 2.8.0、目标 2.8.2
执行项：H8 失败回滚分支
命令或操作：python scripts/hardware_studio_rollback.py --confirm-version 2.8.2 --allow-rollback-test --json
结果：通过；注入点 upload_script，生产 install() 自动回滚
证据：
- 预检：计划 READY、software-bak 不存在、install_studio.sh 不存在
- 注入：mkdir /home/uf/install_studio.sh（目录）
- 批次 FAILED、error_code=TRANSFER_FAILED，message 含
  "upload of install_studio.sh ... failed"，确认失败发生在备份之后
- 回滚：software 目录存在；关键文件大小与基线完全一致
  （python 11120、xarmcore 106831136、xarmdaemon 19247688、xarm_jedi 18795）
- software-bak 不存在；注入目录已被 rmdir；上传的 2.8.2 包已清理
- 失败路径未重启控制器；Studio 进程被 stop_studio 停止
偏差与风险：
- 本次为故意注入的失败，设备最终状态是 FAILED 而非 SUCCESS
- 回滚只恢复文件，不重启 Studio 服务；必须人工重启控制器后再做 strict smoke
- 未测试“回滚本身失败”（H32）；该场景会把设备留在半安装状态，需 L3 与平台恢复流程
后续动作：人工重启并完成急停释放/授权使能后，`hardware_smoke.py --strict` 通过
      （Studio 2.8.0、firmware 2.8.2、servo 7×5.0.19、end_io 3.1.7、
      safe 5.6.15、pwr 5.6.11）；失败回滚测试闭环
```

### 3.8 2026-12-04 H12 全部跳过路径（六项均已达目标）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 普通调试环境（只读）/ 六项全部启用
配置：.h12_config.ini；目标与当前版本一致
      firmware 2.8.2 / studio 2.8.0 / servo 5.0.19 /
      end_io 3.1.7 / safe 5.6.15 / pwr 5.6.11
执行项：H12 全部跳过路径
命令或操作：python scripts/hardware_all_skipped.py --json
结果：通过；生产批次返回 NO_UPGRADE_REQUIRED，退出码 0
证据：
- 预检计划：六项全部 SKIPPED，requires_reboot=false，package 均为 null
- 生产批次：设备状态 NO_UPGRADE_REQUIRED；六个模块均为 SKIPPED；
  batch.succeeded=true、cancelled=false
- boot_id 前后一致（60b18881-ed09-4fe0-9dd0-b7fa6e1ee1c3），未重启
- 锁文件批次前后均不存在；只读会话代理的 blocked 列表为空
  （acquire_upgrade_lock / upload_file / reboot 均未被调用）
- writes_performed=false；未上传、未安装、未复检
偏差与风险：
- 本次六项均为同版本，验证的是“无需升级”分支；READY 路径见 H7/H8
- 只读代理阻断写入口，但版本读取仍通过真实 SSH/SDK/WebSocket 完成
- 批次与预检各建立一次独立会话；三次连接均成功
后续动作：无；H12 闭环
```

### 3.9 2026-12-04 H18 Servo 单轴烧写预览（未烧写）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 维护窗口已就绪 / 只启用 servo
配置：.h18_config.ini；目标 5.0.18（当前 7 轴均 5.0.19）
执行项：H18 单轴烧写只读预览
命令或操作：python scripts/hardware_servo_single_axis.py --preview-only --axis 1 --json
结果：预览通过；零写操作
证据：
- 本地资源检查通过（servo 包与 tools/arm_tool.tar.gz 可读）
- 计划：servo READY，5.0.19 → 5.0.18，requires_reboot=true
- 唯一包：ServoGD32F425App_V5.0.18_debug_20261028.bin
  （SHA256 4c8ee7a9…d01a61，122092 bytes）
- 七轴版本均可读，均为 5.0.19；所选轴 1 与目标不同
- 未获取设备锁、未上传、未烧写、未重启
偏差与风险：
- 仅为预览；H18 实际烧写未执行，状态保持 [ ]
- H23 恢复流程已确认：失败即停、不烧剩余关节；操作员手动重启控制器恢复
  驱动/服务；仍不行再硬重启
- 生产路径会烧写全部 7 轴；单轴脚本只烧所选轴，成功后会形成混合版本
后续动作：操作员显式授权后，用 --axis 1 --confirm-version 5.0.18
      --allow-servo-write --ack-platform-recovery 执行单轴烧写；
      重启窗口内需完成急停释放与授权使能
```

### 3.10 2026-12-04 H18 Servo 单轴烧写（axis 1，5.0.19 → 5.0.18）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 维护窗口 / 只启用 servo / 目标 5.0.18
执行项：H18 单轴烧写（生产 ControllerFlashTool，只烧 1 轴）
命令或操作：
  python scripts/hardware_servo_single_axis.py --axis 1 \
      --confirm-version 5.0.18 --allow-servo-write \
      --ack-platform-recovery --json
结果：烧写成功；重启后复检 axis 1=5.0.18，其余轴保持 5.0.19
证据：
- 计划：servo READY 5.0.19 → 5.0.18，包唯一解析
  （ServoGD32F425App_V5.0.18_debug_20261028.bin，122092 bytes）
- 设备锁获取成功；只上传/烧写 axis 1
- flash：board 1 exit_status=0、flag=T
  YMODEM "Transmission successful (ACK received)"
  "Programming Completed Successfully!"
- 重启：attempted=true、ready=true、等待 57.7s
- 首次复检：get_servo_version(1) code 10（机械臂未使能），脚本退出 1；
  烧写与重启本身成功
- 操作员授权使能后 strict smoke 通过：
  axis 1=5.0.18；axis 2..7=5.0.19；
  firmware 2.8.2 / studio 2.8.0 / end_io 3.1.7 /
  safe 5.6.15 / pwr 5.6.11
偏差与风险：
- 单轴测试后设备处于混合 servo 版本（1 轴 5.0.18，6 轴 5.0.19）
- 首次复检失败是使能状态导致，不是烧写失败；脚本因此退出 1
- 未触发 H23 恢复流程（烧写没有失败）
- 完整 7 轴逐轴烧写仍未执行；H18 记 [~]
后续动作：决定执行完整 7 轴升级到 5.0.18，或把 axis 1 烧回 5.0.19；
      不要在混合版本下长期运行
```

### 3.11 2026-12-04 H18 全轴升级脚本只读预览（未烧写）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 单轴测试后（axis 1=5.0.18，axis 2..7=5.0.19）
执行项：H18 全轴脚本只读预览
命令或操作：python scripts/hardware_servo_full_upgrade.py --preview-only --json
结果：预览通过；零写操作
证据：
- 计划：servo READY，目标 5.0.18，requires_reboot=true
- 包唯一解析：ServoGD32F425App_V5.0.18_debug_20261028.bin
- 预览列出 axes_to_flash=[1..7]（当时尚无断使能探针）
- 未获取设备锁、未上传、未烧写、未重启
偏差与风险：
- 全轴实际烧写未执行；执行前需确认混合版本收尾策略
- 当时预览未显示机械臂使能状态；后续版本已增加只读探针
  motor-enable-states，并在烧写器上传前强制校验断使能
后续动作：操作员显式授权后执行
      --confirm-version 5.0.18 --allow-full-axis-write
      --ack-platform-recovery
```

### 3.12 2026-12-04 H18 全轴第一次运行失败（机械臂仍使能）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 单轴测试后（axis 1=5.0.18，axis 2..7=5.0.19）
执行项：H18 全轴烧写（第一次）
命令或操作：
  python scripts/hardware_servo_full_upgrade.py \
      --confirm-version 5.0.18 --allow-full-axis-write \
      --ack-platform-recovery --json
结果：FAILED；ALL_SUCCEED_FLAG:F；批次耗时 19.1s
证据：
- 预检：servo READY，计划按当时行为包含 axis 1..7
- 批次在第一个失败板卡处停止，后续轴未执行
- 设备进入“驱动已切换、xArmX3-controler / UserProgramServer 已停止”状态
- 批次结果未保留逐板输出，无法从日志直接确认失败轴号
初步误判（已纠正）：
- 最初把失败归因于 axis 1 已处 5.0.18 又被重烧
- 据此增加逐轴版本比对并跳过同版本轴；该改动已撤销（见 §3.13）
原因（项目负责人 2026-12-04 确认）：
- 机械臂在烧写时仍处于使能状态；生产工具明确要求断使能后再烧写
- 首次单轴 axis 1 成功时机械臂是断使能的；此后为复检使能，未再断使能
恢复（已执行）：
- 按 H23 流程手动重启控制器，关节驱动与服务恢复
风险：
- 失败现场未保留逐板输出；后续应为 flash_tool 增加逐板日志
后续动作：断使能后重跑全轴（见 §3.13）
```

### 3.13 2026-12-04 H18 全轴第二次失败与断使能门禁

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / axis 1=5.0.18，axis 2..7=5.0.19
执行项：H18 全轴烧写（第二次；当时仍保留同版本跳过）
命令或操作：
  python scripts/hardware_servo_full_upgrade.py \
      --confirm-version 5.0.18 --allow-full-axis-write \
      --ack-platform-recovery --json
结果：FAILED；ALL_SUCCEED_FLAG:F；批次耗时 19.15s
证据：
- 预览：axis 1 已跳过，axes_to_flash=[2..7]
- 第一块板 axis 2（5.0.19 → 5.0.18，正常降级）立即失败；未继续 axis 3..7
- 与第一次同为约 19s 的失败模式，排除“同版本重烧”是唯一原因
- 设备再次进入驱动已切换、服务停止状态；生产编排未自动重启
结论（项目负责人确认）：
- 反复失败是机械臂未断使能导致；生产工具要求“按急停再松开”断使能
修复（v1.52）：
- 移除 ServoUpgrader 的同版本轴跳过：READY 时烧写 1..axis_count
- ControllerFlashTool 在上传任何文件前读取 SDK rich 上报的
  motor_enable_states；任一轴为 1（使能）、为 -1（上报未到）或读取失败
  都拒绝烧写（DEVICE_NOT_DISABLED / DEVICE_READ_FAILED），不上传文件
- 单轴与全轴脚本预览增加 motor-enable-states 只读探针
恢复（已执行）：
- 控制器已恢复：§3.14 的只读预览可连接并读取六类版本
后续动作：先跑只读预览确认 motor-enable-states 全部 disabled，再授权全轴
风险：
- motor_enable_states 依赖 SDK rich 上报，需在真机预览中确认字段可用
```

### 3.14 2026-12-04 断使能门禁真机只读验证

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / v1.52 断使能门禁
执行项：H18 全轴脚本只读预览（验证 motor_enable_states）
命令或操作：python scripts/hardware_servo_full_upgrade.py --preview-only --json
结果：预览通过；计划 SKIPPED；零写操作
证据：
- 控制器可连接，六类版本可读：
  firmware 2.8.2 / studio 2.8.0 / end_io 3.1.7 /
  safe 5.6.15 / pwr 5.6.11
- servo：7 轴全部 5.0.18
- motor-enable-states：enabled_axes=[]，all_disabled=true
- 计划：servo SKIPPED，requires_reboot=false（全部轴已达标）
- 未获取设备锁、未上传、未烧写、未重启
偏差与风险：
- 7 轴达到 5.0.18 不是本工具全轴路径的结果：本工具两次全轴运行都在第一块
  板失败；当前状态由现场其它烧写产生，具体来源需操作员确认
- 本工具的全轴写路径仍未端到端验证；固定目标 5.0.18 且全部轴已达标，
  预览不会进入写阶段
- motor_enable_states 字段已在实机确认可用（本次为全部断使能）
后续动作：选择 5.0.19 目标进行门禁反例与全轴升级（见 §3.15、§3.16）
```

### 3.15 2026-12-04 断使能门禁反例真机验证（使能时拒绝）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 机械臂处于使能状态 / 目标 5.0.19
执行项：H18 全轴实际命令的断使能反例
命令或操作：
  python scripts/hardware_servo_full_upgrade.py \
      --config .h18_upgrade_config.ini --confirm-version 5.0.19 \
      --allow-full-axis-write --ack-platform-recovery --json
结果：批次 FAILED；DEVICE_NOT_DISABLED；耗时 1.5s；未上传、未烧写、未重启
证据：
- 预览：servo READY 5.0.18 → 5.0.19，axes_to_flash=[1..7]
- motor-enable-states：enabled_axes=[1,2,3,4,5,6,7]，all_disabled=false
- 批次错误：joint motors are enabled on axes [1..7]；生产要求先断使能
  （stage: check_motor_enable）
- 门禁在 ControllerFlashTool 上传前触发；未切换驱动、未重启
- writes_performed=true 仅表示调用了生产批次并写入/释放设备锁，无固件写
偏差与风险：
- 这是一次预期的失败注入；控制器与服务保持正常
后续动作：应当使用“可读的断使能状态”（Studio/控制器断使能，state 0），
      不要按急停——急停会让 get_servo_version 返回 code 10，工具无法预检
      （见 §3.16）。重新预览确认 enabled_axes=[] 后再执行全轴升级到 5.0.19
```

### 3.16 2026-12-04 H18 全轴升级真机通过（5.0.18 → 5.0.19）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 目标 5.0.19 / 可读断使能（Studio 断使能，state 0）
执行项：H18 全轴 Servo 升级（生产 run_upgrade）
命令或操作：
  python scripts/hardware_servo_full_upgrade.py \
      --config .h18_upgrade_config.ini --confirm-version 5.0.19 \
      --allow-full-axis-write --ack-platform-recovery --json
结果：7 轴全部烧写成功；控制器重启；自动复检因使能时机失败，人工复检通过
证据：
- 预检：servo READY，7 轴 5.0.18 → 5.0.19；motor-enable-states 全 disabled
- 批次耗时 192.07s；日志显示 SDK socket 在 17:57:55 因重启断开
- 批次最终 FAILED：get_servo_version(1) code 10（stage: sdk），
  发生在重启后的复检阶段；modules 列表因旧报告缺陷为空
- 操作员在 Studio 使能后，只读预览确认 7 轴全部 5.0.19；
  firmware 2.8.2 / studio 2.8.0 / end_io 3.1.7 /
  safe 5.6.15 / pwr 5.6.11
偏差与风险：
- 自动复检失败是使能时机问题，不是烧写失败；必须在重启窗口内及时使能
- 急停断使能（state 4）会让 get_servo_version 返回 code 10；
  工具需要的是“可读的断使能状态”（state 0、motion enable off）
修复：
- 编排层复检抛异常时保留已执行模块结果（不再 modules=[]）
- 适配器对 code 10 给出急停/未使能的可执行提示
后续动作：自动复检的重启等待/使能窗口需要另行优化（H11）
```

### 3.17 2026-12-04 H19 End IO 断使能门禁反例真机验证（使能时拒绝）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 机械臂处于使能状态 / 目标 3.1.6（当前末端 3.1.7）
执行项：H19 End IO 实际烧写命令的断使能反例
命令或操作：
  python scripts/hardware_end_io_upgrade.py \
      --confirm-version 3.1.6 --allow-end-io-write \
      --ack-platform-recovery
结果：批次 FAILED；DEVICE_NOT_DISABLED；未上传、未烧写、未重启
证据：
- 预览：end_io READY 3.1.7 → 3.1.6；board_id=9、boot_id=9（来源 3.1.7）
- motor-enable-states：enabled_axes=[1..7]，all_disabled=false
- 批次错误：joint motors are enabled on axes [1..7]；
  stage: check_motor_enable；门禁在 ControllerFlashTool 上传前触发
- writes_performed=true 仅表示调用生产批次并写入/释放设备锁，无固件写
偏差与风险：
- 这是一次预期的失败注入；控制器与服务保持正常
后续动作：使用可读的断使能状态（Studio/控制器断使能，state 0）重新预览，
      确认 enabled_axes=[] 后执行实际烧写；不要按急停
后续变更（v1.56）：断使能门禁已限定为 Servo（板号 1-7）；末端板在使能状态
      下不再被拒绝，本反例不再代表当前行为（保留为变更前记录）。
```

### 3.18 2026-12-04 H19 End IO 真机烧写（3.1.7 → 3.1.6，Boot ID 9）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 机械臂使能状态 / 目标 3.1.6（当前末端 3.1.7）
执行项：H19 End IO（板号 9）实际烧写
命令或操作：
  python scripts/hardware_end_io_upgrade.py \
      --confirm-version 3.1.6 --allow-end-io-write \
      --ack-platform-recovery --json
结果：末端模块 INSTALLED；批次 50.29s；自动复检因未使能失败，人工复检通过
证据：
- 预览：end_io READY 3.1.7 → 3.1.6；board_id=9、boot_id=9（来源 3.1.7）
- 烧写与重启完成：模块状态 INSTALLED；批次最终 FAILED 仅发生在复检阶段
- 复检错误：get_servo_version(1) code 10（DEVICE_READ_FAILED，stage: sdk）
- 操作员在 Studio 使能后只读复检：end_io 3.1.6（计划 SKIPPED）；
  servo 7×5.0.19、firmware 2.8.2、studio 2.8.0、safe 5.6.15、pwr 5.6.11 未变
- 原始报告：log/h19_end_io_20261204.json；复检：log/h19_end_io_verify_20261204.json
偏差与风险：
- 自动复检失败是使能时机问题，不是烧写失败（与 H18 §3.16 相同，属 H11）
- 机械臂使能状态下末端烧写成功，确认断使能门禁只适用于 Servo（v1.56）
- 本次只验证新版末端板（3.x → Boot ID 9）；V1.x → Boot ID 1 仍需 V1.x 板（H40）
后续动作：2026-12-04 项目负责人决定暂不恢复，末端保持 3.1.6；H19 保持 [~]，
      直到 V1.x 路径被验证
```

### 3.19 2026-12-04 H20 Safe 板真机烧写（5.6.15 → 5.6.14）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 机械臂使能状态 / 目标 5.6.14（当前 safe 5.6.15）
执行项：H20 Safe（板号 10）实际烧写
命令或操作：
  python scripts/hardware_safe_pwr_upgrade.py --item safe \
      --confirm-version 5.6.14 --allow-safe-write \
      --ack-platform-recovery --json
结果：模块 INSTALLED；批次 105.42s；自动复检因未使能失败，人工复检通过
证据：
- 预览：safe READY 5.6.15 → 5.6.14；board_id=10；
  包 xArmSafeApp_V5.6.14_debug_20250805.bin（48,948 bytes）
- 烧写与重启完成：模块状态 INSTALLED；批次最终 FAILED 仅发生在复检阶段
- 复检错误：get_servo_version(1) code 10（DEVICE_READ_FAILED，stage: sdk）
- 操作员使能后只读复检：safe 5.6.14（计划 SKIPPED）；
  servo 7×5.0.19、firmware 2.8.2、studio 2.8.0、end_io 3.1.6、pwr 5.6.11 未变
- 原始报告：log/safe_flash_20261204.json；复检：log/safe_verify_20261204.json
偏差与风险：
- 自动复检失败是使能时机问题，不是烧写失败（H11）
后续动作：无；Safe 路径闭环
```

### 3.20 2026-12-04 H20 PWR 板烧写后控制器异常（5.6.11 → 5.5.4）

```text
日期 / 执行人：2026-12-04 / 项目负责人
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 机械臂使能状态 / 目标 5.5.4（当前 pwr 5.6.11）
执行项：H20 PWR（板号 11）实际烧写
命令或操作：
  python scripts/hardware_safe_pwr_upgrade.py --item pwr \
      --confirm-version 5.5.4 --allow-pwr-write \
      --ack-platform-recovery --json
结果：模块 INSTALLED；批次 94.17s；重启后控制器未恢复可读状态
证据：
- 预览：pwr READY 5.6.11 → 5.5.4；board_id=11；
  包 xArmPwrApp_V5.5.4_debug_20220817.bin（36,388 bytes）
- 烧写与重启完成：模块状态 INSTALLED；批次最终 FAILED 在复检阶段
- 复检错误：get_servo_version(1) code 10（DEVICE_READ_FAILED，stage: sdk）
- 操作员使能后仍不可读；只读 SDK 诊断：
    get_state=(0,5)（not ready）、error_code=0、warn_code=0
    motor_enable_states=[-1,-1,-1,-1,-1,-1,-1,-1]
    get_servo_version(1)=(10,'*.*.*')
    get_tgpio_version=(0,'3.1.6')
    power_board_version=(0,[0,0,0,0,0,0])
- 按 H23 硬重启（控制器断电重上电）后，state 仍为 5，版本仍不可读
- 原始报告：log/pwr_flash_20261204.json
偏差与风险：
- PWR 5.5.4 烧写后电源板版本上报全 0，控制器停留在 not ready；
  根因待平台/硬件确认（PWR 固件兼容性问题需重点排查）
- 2026-12-07 平台反馈：Safe 与 PWR 驱动应尽量保持**次版本相同**，
  版本差距过大可能不兼容；本事故的 Safe 5.6.14 / PWR 5.5.4 正是
  次版本 6 vs 5，与此提示吻合，但仍待平台最终确认根因
- 控制器仍可通过 SSH/SDK 连接，tgpio 可读，但 servo/safe/pwr 版本不可读
- 由于预检无法完成版本校验，PWR 升回 5.6.11 未执行任何写操作（AGENTS 规则 2）
后续动作：按 H23 停止工具写操作，交给平台/硬件恢复；恢复后先只读确认
      state 0 与六类版本可读，再评估是否继续 H20
```

### 3.21 2026-12-07 PWR 应急恢复烧写（5.5.4 → 5.6.11）

```text
日期 / 执行人：2026-12-07 / 项目负责人授权
设备：XS1305（SN XS130510D43A04）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 控制器 not ready / 目标 PWR 5.6.11
执行项：PWR 板 11 应急恢复（底层路径，跳过整包版本预检）
命令或操作：
  python scripts/hardware_pwr_recovery.py \
      --confirm-version 5.6.11 \
      --allow-pwr-recovery-write --ack-preflight-bypass --json
结果：烧写成功；控制器重启并重连；PWR 恢复为 5.6.11
证据：
- 只读校验：身份/架构/末端版本可读；PWR 包唯一匹配
  xArmPwrApp_V5.6.11_debug_20250703.bin（62,280 bytes，SHA256 5c202c5d…）
- 烧写：board 11、ALL_SUCCEED_FLAG:T、exit 0、YMODEM 成功、
  SINGLE_SUCCEED_FLAG:T、日志 "upgrade success"
- 重启等待 100.59s，wait_until_ready 成功
- 复检 power_board=(0,[5,6,11,5,6,14])：PWR 5.6.11、Safe 5.6.14
- 复检 state=(0,4)、error_code=2、motor_enable_states 全 0；
  servo/tgpio 因 state 4 仍返回 code 10
- 操作员松开急停并在 Studio 使能后，`hardware_smoke.py --strict` 通过：
  firmware 2.8.2 / studio 2.8.0 / end_io 3.1.6 / safe 5.6.14 /
  pwr 5.6.11 / servo 7×5.0.19
- 原始报告：log/pwr_recovery_20261207.json；
  复检：log/post_recovery_smoke_20261207.json
偏差与风险：
- 本次为**应急恢复**，跳过 PreflightService 的整包版本读取（控制器读不到
  servo/safe/pwr 版本）；由项目负责人明确授权，仅烧写 11 号板
- 身份、架构、包唯一匹配与 SHA256 仍完成校验；未绕过包校验
- PWR 5.5.4 的兼容性问题仍需平台/硬件确认，`configs/pwr_config.ini` 已加
  禁止再次执行的警告
后续动作：PWR 已恢复 5.6.11；2026-12-07 项目负责人决定暂停，Safe 保持
      5.6.14、End IO 保持 3.1.6，不再写设备；后续需要时再安排恢复
```

### 3.22 2026-12-07 H13 Ctrl+C 四个安全边界

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：XI1305（SN XI130504F56A13，6 轴）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / configs/.h13_config.ini（六项全开，allow_arm_models=XI1305）
执行项：H13 手动真实 Ctrl+C；每轮都使用完整六项流程
命令：
  python -m xarm_upgrader --config configs/.h13_config.ini --ip 192.168.1.76
结果：三轮全部符合预期；H13 通过

第 1 轮：预检/加锁前边界
- Ctrl+C 在预检期间按下（stage: lock）
- 3.5s 后 STOPPED；未加锁、未上传、未安装、未重启
- 锁文件 LOCK_ABSENT；六类版本未变

第 2 轮：模块边界（Studio 安装期间）
- 12:09:04 按 Ctrl+C；Studio 安装继续，12:10:10 安装完成
- 模块结果：studio INSTALLED（79.9s）；safe STOPPED（未开始）
- 设备 STOPPED（83.9s），未重启；software-bak 保留
- 证明：远端安装不会被客户端 Ctrl+C 强杀，当前模块结束后才停止

第 3 轮：烧写中 + 重启前边界（Safe 板 10）
- 12:20:10 开始烧写 Safe；12:20:11 按 Ctrl+C
- flash.py 继续执行，board 10 在 21.0s 烧写成功；模块 INSTALLED（21.4s）
- 随后在重启检查处 STOPPED（stage: reboot，23.2s）；未重启
- 证明：驱动烧写不被强杀；当前模块结束后停止；不重启
- 复检：firmware 2.8.2 / studio 2.8.2 / servo 6×5.0.19 /
  end_io 3.1.7 / safe 5.6.15 / pwr 5.6.11（strict smoke 通过）

偏差与风险：
- 首次尝试时根分区仅剩 164M，Studio 2.8.2 解包因 No space left on device
  失败；安装器已回滚、software-bak 不存在。清理 /tmp/linux 与 2025 年旧
  Studio 轮转日志后重跑成功。失败路径未自动重启（H23）。
- Studio 安装期间 Ctrl+C 会让客户端等待当前模块完成；本次等待约 66s，
  属预期行为，不是卡死。
- Studio 安装完成后安装器停止的服务未自动重启；随后一次连接因 18330
  探测落空而误选旧固件密码，SSH 认证失败；Studio 恢复后正常。该探测
  回退策略需后续评估（不要在没有 18330 响应时直接认定老固件）。
- Safe 烧写后按要求未重启；servo/end_io 在急停或未使能状态下返回 code 10，
  操作员使能后 strict smoke 通过。
- software-bak 已通过生产 `StudioInstaller.cleanup_backup()` 清理（exit 0），
  清理后 strict smoke 仍通过；根分区可用约 1.1G。

后续动作：H13 标记通过；补记探测回退风险并评估是否需要双密码尝试。
```

### 3.23 2026-12-07 H14 多 IP 串行 + 单台失败继续（单台机械臂）

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：只有一台 XI1305（SN XI130504F56A13）+ DG1000
目标：configs/.h14_ips.txt
  192.168.1.199（不可达，模拟第 1 台失败）
  192.168.1.76（真实机械臂）
配置：configs/.h14_config.ini，六项全开且全部等于当前版本（应全 SKIPPED）
命令：
  python -m xarm_upgrader --config configs/.h14_config.ini \
      --ip-file configs/.h14_ips.txt
结果：失败隔离与串行边界通过；H14 记 [~]

证据：
- 12:27:41 device 1/2 开始；SSH banner 读取失败，8.4s 后
  FAILED [CONNECTION_FAILED]，未重试
- 12:27:50 device 2/2 才开始；重新建立会话、重新读架构/身份/版本
- 12:27:51 计划全部 SKIPPED，NO_UPGRADE_REQUIRED（0.9s），
  未加锁、未写设备、未重启
- 批次 1/2 成功，退出码 1；真实机械臂版本未变
- 日志时间线：第 1 台结束后才出现第 2 台开始，无重叠

局限：
- 只有一台机械臂，第 1 台用不可达 IP 模拟连接失败；无法验证两台真实
  机械臂同时在线时的串行执行与时间线
- “下一台重新建会话、重新读版本”已由真实第 2 台覆盖

偏差与风险：
- Paramiko 连接失败时曾向 stderr 打印原始 traceback；已在
  configure_logging() 中压低 paramiko 日志，本工具保留结构化错误。

后续动作：具备第二台机械臂时补测两台真机串行；H14 在此之前保持 [~]。
```

### 3.24 2026-12-07 H15 重跑语义

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：XI1305（SN XI130504F56A13，6 轴）+ DG1000
配置：configs/.h14_config.ini（六项全等于当前版本）
命令（连续执行两次，两个独立进程）：
  python -m xarm_upgrader --config configs/.h14_config.ini \
      --ip 192.168.1.76
结果：H15 通过

证据：
- 第 1 次 12:31:29：重新建立会话 → 架构/身份/六类版本 → 重新生成计划；
  六项全部 SKIPPED，NO_UPGRADE_REQUIRED，1.2s，退出码 0
- 第 2 次 12:31:32：再次独立连接、重新识别、重新读版本、重新计划；
  结果相同，1.2s，退出码 0
- 两次均未获取设备锁、未写设备、未重启、未复检
- 部分状态重跑（H13 §3.22）也按实时版本判定：Studio 2.8.2 安装后下一次
  运行计划为 studio=2.8.2(skip)、safe:5.6.14->5.6.15，没有沿用旧计划

偏差与风险：
- 每次 CLI 都是新进程，不读取任何历史状态；`api.run_upgrade()` 每次重新
  加载配置并构造新的 BatchManager/会话。
- 本次两次运行均为全部跳过；真实写操作后的重跑在 H13/H18/H19/H20 中已
  分别覆盖。

后续动作：无需补测。
```

### 3.25 2026-12-07 H16 退出码与汇总

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：XI1305（SN XI130504F56A13，6 轴）+ DG1000
结果：H16 通过

A 无需升级（0）：
  python -m xarm_upgrader --config configs/.h14_config.ini \
      --ip 192.168.1.76
  → 1/1 成功，NO_UPGRADE_REQUIRED，六项 SKIPPED，退出码 0

B 阻断（1）：
  python -m xarm_upgrader --config upgrade_config.ini --ip 192.168.1.76
  （默认配置不含 allow_arm_models）
  → 0/1 成功，BLOCKED [DEVICE_IDENTITY_INVALID]，
    “arm model XI1305 is not supported for upgrade”，退出码 1

C 失败（1）：
  python -m xarm_upgrader --config configs/.h14_config.ini \
      --ip 192.168.1.199
  → 0/1 成功，FAILED [CONNECTION_FAILED]，8.3s，退出码 1

D 配置错误（2）：
  python -m xarm_upgrader --config configs/.missing_h16.ini \
      --ip 192.168.1.76
  → error [CONFIGURATION_INVALID] configuration file not found，退出码 2

E 资源错误（2）：
  python -m xarm_upgrader --config configs/.h16_missing_resource.ini --check
  （package_root 故意指向不存在目录）
  → error [RESOURCE_INVALID] package root is missing，退出码 2

F 停止（1）：
  H13 §3.22 三轮取消均为 STOPPED，退出码 1

汇总输出：
- 批次：`Batch result: X/Y device(s) successful` 与取消说明；
- 设备：状态、错误码/消息；
- 模块：逐项状态（SKIPPED/INSTALLED/FAILED/STOPPED/PENDING）；
- 批次 warnings（如 XI1305 临时允许）。

偏差与风险：
- 本轮未执行新的写升级；“成功升级 = 0”由 exit_code_for_batch 单测
  以及既有 H7/H8/H18–H20 的成功生产 run_upgrade 记录覆盖。
- B 的阻断发生在身份校验，未读取版本、未加锁、未写设备。
- D/E 均在连接设备前失败，未产生任何设备 I/O。

后续动作：无需补测；H16 标记通过。
```

### 3.26 2026-12-07 H17 真实并发锁冲突

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：XI1305（SN XI130504F56A13，6 轴）+ DG1000
结果：H17 通过

步骤：
1. 前置检查：/run/xarm_upgrade.lock 不存在；
2. 进程 A（client_id=h17-holder）独立启动：连接 → acquire_upgrade_lock()
   → 写入锁 → 保持 6s；
3. 进程 B（client_id=h17-contender，另一个 OS 进程）连接后尝试加锁：
   - 期望并实际得到 DeviceBusyError（DEVICE_BUSY）；
   - 读取锁文件，client_id 仍为 h17-holder，pid 5232；
   - 进程 B 未删除、未覆盖锁；
4. 进程 A 保持 6s 后主动 release 并退出；
5. 再次读取锁：LOCK_ABSENT。

证据（JSON）：
  contender_blocked = true
  error_code = DEVICE_BUSY
  lock_visible_during_conflict = true
  lock_holder_client = h17-holder
  lock_holder_pid = 5232
  lock_left_after_holder_release = false

说明：
- 两个客户端使用不同 client_id，判定为 FOREIGN，因此第二个客户端无法
  核实持有者 PID，按占用处理；这是保守策略的预期结果。
- 同一 client_id 下 PID 存活返回 HELD 的路径由 H6 的 lock smoke 覆盖。
- 进程 B 没有执行任何释放/删除动作；锁只在持有者 A 主动释放后消失。

后续动作：无需补测。
```

### 3.27 2026-12-07 H21 真实 flash.py 输出解析

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：XI1305（SN XI130504F56A13，6 轴）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 真实 flash.py（H18/H20 留下的
      /home/uf/joint_lite6_flash_tool/）
执行项：H21 真实输出解析；退出码 0 但 ALL_SUCCEED_FLAG:F 仍判失败
命令：
  python scripts/hardware_flash_output_probe.py --ip 192.168.1.76 \
      --allow-output-probe --json
结果：通过

探针路径与安全边界：
- 远端真实 flash.py 的 flash_joint_firmware(6, [])：servo_ids 为空时在
  驱动切换前返回 False；
- 未 kill 服务、未 rmmod/insmod、未 chmod、未打开串口、未上传、未烧写、
  未使能、未重启；writes_performed=false；
- 只执行两条远端命令：test -f flash.py、python3 -c 空列表探针。

真实 stdout/stderr（原样）：
  stdout: PROBE_RET: False
  stderr:
    INFO:flash:[JointUpgrade] joint upgrade thread start
    ERROR:flash:servoids is empty
    INFO:flash:[JointUpgrade] joint upgrade thread over
    INFO:flash:[JointUpgrade] ALL_SUCCEED_FLAG:F

判定：
  exit_status = 0
  flag = F
  judged_succeeded = false
  failures = ["ALL_SUCCEED_FLAG:F reported"]
  探针步骤 exit-status-zero / flag-is-false / judged-as-failure 全部通过

成功输出回放（真机归档，非现场重烧）：
- log/h18_servo_axis1_20261204.json 的 output_tail（board 1，exit 0，
  ALL_SUCCEED_FLAG:T、SINGLE_SUCCEED_FLAG:T,1）回放：
  flag=T、single=((1,true))、judged_succeeded=true；
- log/pwr_recovery_20261207.json 的 output_tail（board 11，exit 0，
  flash.py 将板号 11 显示为 1）回放结果同上；
- 样本固化在 tests/fixtures/flash_output/，由
  tests/unit/test_flash_output_judgement.py 覆盖。

偏差与风险：
- 本次 F 来自真实 flash.py 的“空 servo 列表”失败路径，不是 YModem
  烧写失败；解析器只看标记与退出码，不区分为何失败；
- 2026-12-04 H18 全轴两次真实 YModem 失败同样是退出码 0 +
  ALL_SUCCEED_FLAG:F 并被判 FAILED，但当时未保留逐板原始输出；
- ALL_SUCCEED_FLAG:T 本身仍只表示 YModem 完成，不证明版本正确；版本
  必须在整机重启后复检。
- 原始报告：log/h21_probe_20261207.out（JSON 前有 SDK 启动行）、
  log/h21_probe_20261207.err（空）。

后续动作：无需补测；若平台提供 YModem 失败原始输出，可追加回放样本。
```

### 3.28 2026-12-07 H24 `flash_retry=0` 真机证据（auth.log 回查）

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：XI1305（SN XI130504F56A13，6 轴）+ DG1000
环境：192.168.1.76 / 读取控制器 /var/log/auth.log.1（2026-12-04 轮转）
执行项：H24 失败板是否只调用一次
方法：不回烧设备；只回查 2026-12-04 H18 全轴两次真实失败时间窗内的
      sudo 命令记录，并按本工具的 sudo 包装形式（/bin/sh -c）筛选。
结果：H24 通过

证据：
- 第一次全轴失败窗口（2026-12-04 16:22:35，ALL_SUCCEED_FLAG:F）：
    Dec  4 16:22:35 ... COMMAND=/bin/sh -c python3 \
      /home/uf/joint_lite6_flash_tool/flash.py 7 1 0 600
  同窗口内该板命令计数 = 1；失败后没有第二次调用。
- 第二次全轴失败窗口（2026-12-04 17:27:42，ALL_SUCCEED_FLAG:F）：
    Dec  4 17:27:42 ... COMMAND=/bin/sh -c python3 \
      /home/uf/joint_lite6_flash_tool/flash.py 7 2 0 600
  同窗口内该板命令计数 = 1；失败后没有第二次调用。
- 对比：16:55:07–16:56:16 同一板 7 1 出现 5 次调用
  （第 3/4 参数依次为 0,0,0,1,1），命令形式为
  COMMAND=/usr/bin/python3 ...，不是本工具的 /bin/sh -c 包装；该 3 软 +
  2 硬序列与生产工具的 5 次重试一致，来自另一个客户端，不是本工具行为。
- 代码审计：
  - config/loader.py 的 _parse_flash_retry 只接受 0；
  - UpgradeContext 构造函数拒绝 flash_retry != 0；
  - ControllerFlashTool.flash 对每块板只调用一次 _flash_one，失败立即
    break，没有重试循环；
  - 单测 test_flash_never_retries 与
    test_first_board_failure_stops_remaining_boards 锁定该行为。

偏差与风险：
- auth.log 只能证明 sudo 命令调用次数；本工具一条 flash.py 命令只带一个
  板号，因此“一次命令”等于“一次板级调用”。
- 2026-12-04 失败时尚未增加逐板输出日志，但命令计数与 19.1s/19.15s 的
  单次失败时长一致。
- 本次未触发新的烧写失败；没有额外写设备。

原始证据：log/h24_authlog_20261207.txt
后续动作：无需补测。
```

### 3.29 2026-12-07 H25 板号 8/12 范围拒绝

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：XI1305（SN XI130504F56A13，6 轴）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 只读身份读取
执行项：H25 板号 8（FT）与 12（基板）必须被拒绝且不执行命令
命令：
  python scripts/hardware_board_scope_probe.py --ip 192.168.1.76 \
      --allow-scope-probe --json
结果：通过

安全边界：
- 只连接并读取架构/身份；不获取设备锁、不上传、不烧写、不使能、不重启；
- ControllerFlashTool 的会话被 NoIoSession 代理包住：
  execute_command / upload_file / read_motor_enable_states 一旦被调用就
  立即抛错，因此不会触达设备；
- writes_performed=false。

结果：
- 板号 [8]：
    failure_step=check_boards
    error_code=FLASH_PROTOCOL_FAILED
    reason="unsupported board ids: [8]; board 8 (FT) and 12 (base) are
            outside the current production scope"
    boards_executed=0；remote_commands=[]；uploads=[]；
    motor_enable_reads=0
- 板号 [12]：同上，reason 中为 [12]
- 混合 [1, 8]：在 check_boards 直接拒绝，未先烧写合法的板 1
- 三个用例的 no_remote_io 均为 true

说明：
- 拒绝发生在上传烧写工具、上传 BIN、读取电机使能状态之前；
- 板号 1-7、9、10、11 的允许集合不受影响。

偏差与风险：
- 本探针不验证板号 8/12 的实际烧写行为（本就不在生产范围）；
- 依赖源码中的 ITEM_BY_BOARD / REMOTE_BIN_BY_BOARD 白名单；若生产范围
  变化，必须同时更新白名单与文档。

原始报告：log/h25_scope_20261207.out
后续动作：无需补测。
```

### 3.30 2026-12-07 H26 上传中网络中断（故障注入）

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：XI1305（SN XI130504F56A13，6 轴）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 固件包 xarmcontroller-aarch64-2.8.2.tar.gz（19,476,480 bytes）
执行项：H26 上传中网络中断
命令：
  python scripts/hardware_upload_interrupt.py --ip 192.168.1.76 \
      --allow-interrupt-test --json
结果：通过

注入方式与安全边界：
- 使用真实 SSH/SFTP；ParamikoSshTransport 被 InterruptingTransport 包装；
- sftp.put 进度回调到 25% 时抛错并关闭底层连接，模拟上传中断；
- 测试专用远端名：/home/uf/xArm/tmp-h26-upload-interrupt 与
  /home/uf/install_firmware_h26.sh，不使用生产临时文件；
- 注入前确认两个测试路径都不存在；
- 正常会话先获取设备锁，结束后释放；
- 注入后所有命令被阻断，安装脚本不可能执行；
- 测试后用正常会话删除残包；不删除安装日志。

证据：
- 上传：attempted=true，interrupted=true，
  sent_at_abort=4,882,432 / total=19,476,480 bytes；
  upload_completed=false；
- 安装报告：failure_step=transfer，error_code=TRANSFER_FAILED，
  reason="injected network interruption during upload after
  4882432/19476480 bytes (stage: transfer)"；
  steps 只有 ["check_package"]，没有 upload_script/run_install；
- 注入会话尝试的命令只有 ["uname -m", "rm -f ...install_firmware_h26.sh"]；
  后者在中断后被阻断，未执行；
- 安装日志 stat 前后一致（1796358211 853），说明安装脚本未运行；
- 远端残包大小 4,882,432 bytes，随后 cleanup 返回 0，测试路径均不存在；
- 没有 reboot 命令；会话与锁均正常关闭/释放。

判据：
  transfer_failed        = true
  install_not_started    = true
  no_reboot              = true
  install_log_unchanged  = true
  partial_file_removed   = true
  succeeded              = true

偏差与风险：
- 中断由客户端在 SFTP 进度回调处主动触发并关闭连接，不是物理断网；
  应用侧看到的是同一种 TransferError；
- 本测试直接调用生产 FirmwareInstaller，不经过完整批次编排；编排层的
  失败停机和“不重启”已在 H13/H14/H16 覆盖；
- 测试确实向设备写入了一个 4.88 MB 的部分临时文件，随后删除；
  除此之外没有安装、使能或重启。

原始报告：log/h26_upload_interrupt_20261207.out
后续动作：无需补测。
```

### 3.31 2026-12-07 H27 执行命令中网络中断（故障注入）

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：XI1305（SN XI130504F56A13，6 轴）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 命令 sleep 30
执行项：H27 执行命令中网络中断
命令：
  python scripts/hardware_command_interrupt.py --ip 192.168.1.76 \
      --allow-command-interrupt-test --json
结果：通过（第一次运行暴露传输层边界，修复后复测通过）

用例 1：超时
- command=sleep 30，timeout=1s，无主动断连；
- 结果：RemoteCommandError，error_code=REMOTE_COMMAND_FAILED，
  message="remote command timed out after 1s while reading output"，
  elapsed=1.041s，drop_fired=false。

用例 2：执行中关闭连接
- command=sleep 30，timeout=5s，执行 0.5s 后由测试包装器关闭底层 SSH；
- 结果：RemoteCommandError，error_code=REMOTE_COMMAND_FAILED，
  message="remote command did not return an exit status; the connection
  may have been closed"，elapsed=0.504s，drop_fired=true。

设备状态：
- 中断后用新会话重连成功，架构 aarch64；
- 全程只执行 sleep，不写设备、不获取锁、不安装、不烧写、不重启；
  writes_performed=false。

第一次运行的实际结果与修复：
- 用例 1 的消息为空："cannot read remote output: "（paramiko 的
  socket.timeout 无文本）；已改为明确超时信息。
- 用例 2 返回了 exit_status=-1 的“普通结果”，走成 unexpected_success；
  这是 paramiko 在通道关闭、未取得退出码时的哨兵值，不是真实退出码。
- 修复 src/xarm_upgrader/infrastructure/ssh/paramiko_transport.py：
  1. recv 抛 TimeoutError 时输出 "timed out after Xs while reading output"；
  2. recv/stderr/exit-status 阶段的 SSHException/OSError/EOFError 统一转
     RemoteCommandError；
  3. recv_exit_status() < 0 时抛 RemoteCommandError，不把 -1 当普通退出码。

判据：
  timeout_determinable    = true
  drop_determinable       = true
  device_reachable_after  = true
  no_writes               = true
  succeeded               = true

偏差与风险：
- 断连由客户端定时器关闭真实 SSH 连接模拟，不是物理断网；应用侧只看到
  传输层异常。
- 远程 sleep 30 在通道关闭后可能短暂残留，随后自行退出，无设备影响。
- 本次未验证“命令已执行但结果不可知”的业务恢复；按现有策略失败即停，
  不自动重试。

原始报告：log/h27_command_interrupt_20261207.out
后续动作：无需补测。
```

### 3.32 2026-12-07 H28 重启等待中网络中断（故障注入）

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：XI1305（SN XI130504F56A13，6 轴）+ DG1000（SN DG100022050L01）
环境：192.168.1.76 / 维护窗口 / 6 轴断使能
执行项：H28 重启等待中网络中断
命令：
  python scripts/hardware_reboot_wait_interrupt.py --ip 192.168.1.76 \
      --allow-reboot-wait-interrupt
结果：通过（前两轮暴露重启路径回归与恢复时机问题，修复后复测通过）

过程：
- 重启前：架构 aarch64、身份可读、read_motor_enable_states 全部 False；
  记录 boot_id、journal 启动列表与 auth.log 重启计数。
- 只下发一次 sudo reboot（reboot_calls=1）。
- 等待阶段注入客户端网络中断：0.5s 后 wait_until_ready() 抛
  ConnectionError。
- RebootService 结果：
    attempted=true, ready=false, succeeded=false, waited_s=0.834
    reason="device did not become ready (ConnectionError: injected: the
    client lost network access while waiting for the reboot
    (stage: reboot-wait))"
    reboot_calls=1, wait_calls=1
- 未重发重启。SSH 端口在 3.0s 后关闭，确认设备确实进入重启。
- 独立用新会话等待恢复：attempts=1、ready=true；boot_id 变为
  ffd3f86f-f33f-4285-bb57-270a1dff744d，架构仍为 aarch64。
- journal 启动列表只增加 1 个新 boot；auth.log 在关机时未落盘本次
  sudo reboot 记录，因此只作后备证据。
- 全程只下发 sudo reboot；不升级、不上传、不烧写、不使能。

判据：
  reboot_wait_failed             = true
  reboot_command_sent_once       = true
  wait_called_once               = true
  controller_went_down           = true
  controller_recovered           = true
  boot_id_changed                = true
  device_reported_one_new_boot   = true
  reboot_count_source_available  = true
  exactly_one_reboot             = true
  succeeded                      = true

本次真机暴露并修复：
1. H27 加固后，sudo reboot 断开连接会抛 RemoteCommandError；
   XArmControllerSession.reboot() 与 RebootService 原本只把 ConnectionError/
   OSError/EOFError/TimeoutError 当预期断连，导致正常重启被当成异常
   上抛，RebootService 无法进入等待和失败判定。两处均加入
   RemoteCommandError；会话的 boot_id 读取、wait_until_ready() 的 SSH
   探测与 connect 阶段也纳入，避免重启/重连抛未处理异常。
2. 恢复阶段端口刚开时 SSH 可能尚未稳定（实机出现 "Timeout opening
   channel"）；探针改为在总时限内换新会话重试，而不是一次失败即判
   设备未恢复。
3. 关机会让 rsyslog 来不及写入 sudo reboot 的 auth.log 记录；重启次数
   改以 journal 启动列表为准，auth.log 仅在后备时使用。

偏差与风险：
- 网络中断在客户端注入（等待阶段直接抛连接错误），不是物理断网。
- 注入点在“等待开始后 0.5s”，未覆盖“等待预算耗尽”分支（H36）。
- 重启会丢弃控制器内存状态；本次未持锁，锁不存在残留。
- 第一次运行因 6 轴处于使能状态被安全门禁拒绝，未重启、零写操作。

原始报告：log/h28_reboot_wait_interrupt_20261207.out
后续动作：H29 已通过；H30、H31、H35、H36、H37 待执行。
```

### 3.33 2026-12-07 H29 控制器磁盘不足（故障注入）

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：XI1305（SN XI130504F56A13，6 轴）+ DG1000（SN DG100022050L01）
环境：192.168.1.76；/dev/full 可写；未填满真实分区
执行项：H29 控制器磁盘不足
命令：
  python scripts/hardware_disk_full.py --ip 192.168.1.76 \
      --allow-disk-full-test
结果：通过

过程：
- 预检：架构 aarch64、身份可读；/dev/full 是字符设备且可写；dd 写入
  返回 "No space left on device"（rc=1），确认内核 ENOSPC 语义；
  测试脚本不存在、设备锁不存在。
- 获取设备锁；把安装器 REMOTE_WORK_DIR 临时指向 /dev、包名改为 full。
- 用真实 19,476,480 bytes 固件包走真实 SFTP 上传；内核 ENOSPC 使
  sftp.put 失败。
- 安装器返回 failure_step=ssh、error_code=TRANSFER_FAILED，reason=
  "upload of xarmcontroller-aarch64-2.8.2.tar.gz to /dev/full failed:
  Failure"；步骤只有 check_package。
- 没有 upload_script / run_install，没有 chmod、烧写或重启；测试包装器
  还会阻断除清理命令外的任何远端命令（本次未触发阻断）。
- 安装日志 stat 前后一致（853 1796358211）；测试脚本不存在；/dev/full
  仍是字符设备；设备锁已释放；安装器模块常量已恢复。

判据：
  transfer_failed              = true
  install_not_started          = true
  no_reboot                    = true
  no_flash_command             = true
  install_log_unchanged        = true
  dev_full_still_present       = true
  enospc_device_confirmed      = true
  cleanup_complete             = true
  upload_reached_enospc_target = true
  succeeded                    = true

偏差与风险：
- 用 /dev/full 触发真实内核 ENOSPC，而不是填满控制器分区；paramiko 对
  SFTP 写失败只报告笼统的 "Failure"，因此额外用 dd 预检证明该设备确实
  返回 ENOSPC。
- 本次覆盖“上传阶段磁盘不足”；“解压阶段磁盘不足”会走 run_install
  非零分支，由 H31 覆盖。
- 设备锁是本次唯一的真实写入（/run/xarm_upgrade.lock），已释放。

原始报告：log/h29_disk_full_20261207.out
后续动作：H30 已执行（`[~]`）；H31、H35、H36、H37 待执行。
```

### 3.34 2026-12-07 H30 包损坏（本地预检）

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：未连接设备；使用真实发布包
      packages/firmware/xarmcontroller-aarch64-2.8.2.tar.gz
环境：本地 Windows；探针用 SpyFactory 记录并阻止一切连接
执行项：H30 包损坏 / SHA256 不匹配
命令：
  python scripts/hardware_corrupt_package.py --ip 192.168.1.76 \
      --allow-package-integrity-test
结果：通过

范围确认：
- 生产工具 xarm_new_product_tool 没有 SHA256/MD5 包防篡改校验：
  grep sha256/md5/hashlib/checksum 只命中 WebSocket 握手；
  common/transport/ssh.py:289 只比对上传后的文件大小；
  handlers/tools/cmds/remote_cmd.py:383-401 只检查 Studio 关键文件非空，
  大小相等检查已被注释掉。
- 因此本工具与生产工具保持一致：SHA256 只用于报告留痕，不做防篡改；
  H30 只要求“损坏归档在连接设备前被本地预检阻断”。

用例 1：截断归档
- 把真实包截断为 64 bytes；
- 本地预检：RESOURCE_INVALID，"cannot read firmware package ...:
  ReadError('truncated header')"；
- 真实 CLI `--check`：exit=2，输出包含 RESOURCE_INVALID；
- run_upgrade：抛 RESOURCE_INVALID，SpyFactory open_calls=0；
- 结论：坏包在连接设备之前被阻断。

用例 2：重新打包并修改控制器二进制（行为记录，非判据）
- 解包真实包，给控制器二进制追加 1 byte 后重新打包；归档结构合法；
- SHA256 由 e4a8f4f4... 变为 d4e7a5a8...，文件大小 6,925,092 bytes；
- 本地预检：passed=true；
- 生产 PackageValidator：accepted=true，返回新 SHA；
- run_upgrade：SpyFactory open_calls=1（探针立即阻断，未接触真实设备）；
- 结论：与生产工具一致，不做 SHA 防篡改；该结果只记录，不判失败。

判据：
  corrupt_archive_blocked        = true
  corrupt_cli_blocks             = true
  corrupt_blocked_before_connect = true
  succeeded                      = true

本次修复：
1. run_upgrade() 在创建批次、连接设备之前调用
   validate_local_resources()，坏包不再等到连接后才发现；
2. 固件/Studio/驱动工具归档读取捕获 EOFError，截断 gzip 不再抛裸异常。

风险：
- 现有校验能阻断截断/不可读归档，但不防篡改，也不保证发现所有位级
  损坏；发布包仍需通过受信渠道分发。
- 若后续平台要求防篡改，需要另行定义 manifest 或签名格式。

原始报告：log/h30_corrupt_package_20261207.out
后续动作：H31、H35、H36、H37 待执行。
```

### 3.35 2026-12-07 H43 CO0 置高 + 复检（通过）

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：192.168.1.76 / XI1305 + DG1000 / aarch64 / 6 轴
环境：固件 2.8.2；Studio 2.8.2；safe 5.6.15；pwr 5.6.11
执行项：H43 CO0 置高 + 使能复检
脚本：scripts/hardware_co0_enable_probe.py
```

生产工具审计：

- `xarm_new_product_tool` 没有 CO0 / `set_cgpio_digital` 调用，也没有
  “先置 CO0 高再使能”的升级流程；
- 只有 `command/api_test_cmd.py:22-24` 的 `motion_enable(True)` →
  `set_mode(0)` → `set_state(0)` 测试命令，以及 `handlers/fittings`
  的直接关节使能寄存器命令。因此 H43 是新增流程，不是移植。

只读预览（通过）：

- preflight：aarch64，身份 `XI130504F56A13` / `DG100022050L01`；
- 控制器：state=4、mode=0、error_code=0、warn_code=0；
- 电机：6 轴全部断使能；
- CO0：function=0（通用输出），configuring=0；
- 版本：servo/end_io code 10；firmware/studio/safe/pwr 可读；
- 预览判据 `succeeded=true`，零写操作。

实际写 CO0（第一次，失败后已恢复）：

- `set_cgpio_digital(CO0, 1)` 返回 **code 1**；
- 但 rich 上报随后显示 `cgpio_digital_output_configuration_io_status=1`，
  说明命令**实际生效**，只是返回码不可信且有延迟；
- 第一次恢复逻辑在延迟窗口内读到 0，误判为无需恢复；随后人工把 CO0
  写回 0 并确认回读 0，电机始终断使能。

实际使能（第二次，未完成）：

- `set_cgpio_digital(CO0, 1)` 返回 code 1，回读确认 CO0 已置高；
- `motion_enable(True)` 返回 code 0，但 SDK 日志为
  `[motion_enable], xArm is not ready to move`，电机状态仍全部断使能；
- 控制器随后报告 `error_code=2`（急停 IO 触发），servo axis 1
  `status=1, code=40`；
- 探针未继续 `set_mode` / `set_state`，并在恢复阶段重新下发
  `motion_enable(False)` 与 CO0=0，回读均通过；
- 期间 servo 版本曾变为可读（6 轴 `5.0.19`），但 end_io 仍 code 10。

CO0-only 复测（2026-12-07，未调用 `motion_enable`，通过）：

- `set_cgpio_digital(CO0, 1)` 返回 code 1，但回读 `configuring=1`；
- 控制器状态变为 state=5、error_code=2，电机仍全部断使能；
- `get_servo_version(1..6)` 全部返回 `(0, '5.0.19')`，实测等待 1.242s；
- `get_tgpio_version()` 返回 `(0, '3.1.7')`，实测等待 0.002s；
- **确认仅 CO0 置高即可同时读取 servo 与 end_io 版本，不需要使能电机**；
- 探针随后把 CO0 恢复 0，回读成功；电机仍断使能；
- 说明：较早一次 20s 超时未读到 end_io，是低→高后末端板初始化/上报延迟
  导致；以“轮询到版本可读”为准，不能用固定短等待判断。

生产集成验证（2026-12-07，真机）：

- 用真实 `XArmControllerSession` 调用生产 `VerificationService.verify()`，
  注入 `session.verification_output`；
- 首次 `read_versions()` 因 servo code 10 失败；
- 服务自动置高 CO0 并重试，读取成功：servo 6 轴 `5.0.19`、end_io `3.1.7`；
- 复检结果：servo `VERIFIED`、end_io `VERIFIED`；其它未启用模块按
  `SKIPPED` 记录版本；
- 结束后 CO0=0、电机断使能，`VerificationService` 正常返回；
- 这说明生产编排不需要 `motion_enable` 即可完成 servo/end_io 复检。

新增安全行为：

1. `set_cgpio_digital` / `motion_enable` / `set_mode` / `set_state`
   是否成功以回读为准，不能只看返回码；
2. 只要尝试过写 CO0 或使能，恢复阶段必须重新下发“断使能 + CO0 原值”，
   不能因当前回读等于原值而跳过；
3. 完整使能路径在 `error_code != 0` 时拒绝；CO0 复检路径不使能电机，
   允许在 error 状态下只读；
4. `VerificationService` 仅在首次读取失败且计划包含 servo/end_io 时启用
   CO0；正常读取成功时不触碰 CO0；
5. `--co0-only` 探针模式：只置 CO0 并等待版本可读，不调用 `motion_enable`。

判据（CO0-only）：`co0_high_confirmed=true`、`servo_versions_readable=true`、
`end_io_version_readable=true`、`sdk_versions_readable=true`、`restored=true`、
`succeeded=true`。

后续动作：
1. 生产 `VerificationService` 已接入 CO0 复检；下一步应在一次真实
   `run_upgrade()` 重启后验证完整六类复检（H11）。
2. 控制器当前仍有 `error_code=2`（急停 IO 触发）；生产 CO0 路径不依赖
   使能，但完整使能路径仍需操作员释放急停/清除错误后再评估。
3. 本次未自动 `clean_error()`、未自动重启；CO0 已恢复 0，电机断使能。

### 3.36 2026-12-07 H11 生产 run_upgrade 重启后六类复检（通过）

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：192.168.1.76 / XI1305 + DG1000 / aarch64 / 6 轴
环境：固件 2.8.2；Studio 2.8.2 → 2.8.0；servo 5.0.19；end_io 3.1.7；
      safe 5.6.15；pwr 5.6.11；控制器 error_code=2（急停 IO），电机断使能
执行项：H11 生产 run_upgrade() 端到端复检
配置：configs/.h11_config.ini
脚本：scripts/hardware_post_reboot_verify.py
原始输出：log/h11_actual_20261207.out
```

计划（生产 `PreflightService.build_plan()`）：

- firmware `2.8.2 = 2.8.2` → `SKIPPED`
- studio `2.8.2 → 2.8.0` → `READY`，唯一包
  `xarmstudio-aarch64-2.8.0.tar.gz`
- servo `5.0.19 = 5.0.19` → `SKIPPED`
- end_io `3.1.7 = 3.1.7` → `SKIPPED`
- safe `5.6.15 = 5.6.15` → `SKIPPED`
- pwr `5.6.11 = 5.6.11` → `SKIPPED`
- `requires_reboot=True`；`allow_arm_models=XI1305` 仅测试例外。

实际执行（生产 `run_upgrade()`）：

- 获取设备锁 → 模块 1..6 按固定顺序执行；
- Studio 安装：上传 `163.6 MB`（9.3s）、备份、安装脚本 25s、关键文件
  校验，模块耗时 58.6s；
- 其余五项按计划 `SKIPPED`；
- **只重启一次**：`16:39:38` 下发，`16:41:48` 控制器重新就绪，
  等待 132.3s；重启前后内核 `boot_id` 不同：
  `ffd3f86f-...` → `6004b259-...`；
- 复检首次读取因 servo code 10 失败，日志明确记录
  `version read failed; setting CO0 high and retrying without enabling the arm`；
  生产 `VerificationService` 自动置高 CO0 并重试，随后读取成功；
- 复检结果：
  - firmware `SKIPPED`，复检 `2.8.2`，未变化；
  - studio `VERIFIED`，复检 `2.8.0`；
  - servo `SKIPPED`，复检 `5.0.19`（6 轴）；
  - end_io `SKIPPED`，复检 `3.1.7`；
  - safe `SKIPPED`，复检 `5.6.15`；
  - pwr `SKIPPED`，复检 `5.6.11`；
- 复检通过后执行清理（Studio 备份删除）；
- 设备最终 `SUCCESS`，批次 `1/1` 成功，退出码 `0`，总耗时 201.1s；
- 结束后 CO0=0、电机 6 轴全部断使能；全程未调用 `motion_enable`、
  `set_mode`、`set_state` 或任何运动接口。

测试台预检 CO0 说明（重要）：

- 当前控制器 `error_code=2`，且 **读取身份后** servo 状态会回到 3，
  `get_servo_version` 返回 code 10；仅靠事先置高 CO0 不足以让生产预检
  读到版本。
- 真机确认：CO0 必须在身份读取期间就为高；身份读取完成后把 CO0 拉低
  再拉高，servo 版本窗口重新打开（约 1s），随后需轮询重试。
- 因此 H11 测试台通过 `run_upgrade(factory=...)` 注入
  `Co0TogglingSession`：生产预检仍完成架构、SN、机型、控制器、版本和
  包校验，但测试台在身份读取后切换 CO0，并在窗口内重试版本读取。
- **测试台注入是当时的验证方式。** 生产现已提供显式受控的配置项
  `common.preflight_co0`（H44，§3.38；CLI 临时开关已于 v2.15 移除），
  默认关闭；未开启时生产预检仍不会自动置高 CO0，servo/end_io 不可读
  仍会阻断。2026-12-07 已用该开关完整复跑 `run_upgrade()` 与恢复
  （H45，§3.39）。
- `run_upgrade()` 新增可选 `factory` 参数仅用于测试台注入；默认仍使用
  `XArmControllerFactory`，CLI 未改变。

判据：计划六项完整、恰好一个 `READY`、`requires_reboot=True`；批次
`SUCCESS`；六类复检状态与版本符合计划；`boot_id` 变化；CO0 恢复原值；
电机断使能；退出码 `0`。全部满足。

后续动作：

1. 当前设备 Studio 已降为 `2.8.0`；已在同日通过
   `configs/.h11_restore_config.ini` 恢复到 `2.8.2`（§3.37）。
2. 生产预检 CO0 已作为显式受控能力实现并验证（H44，§3.38）；默认
   仍关闭，未开启时行为不变。
3. 控制器 `error_code=2` 仍未清除；本项未调用 `clean_error()`、未额外
   重启、未使能电机。

### 3.37 2026-12-07 H11 后续：Studio 恢复到 2.8.2

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：192.168.1.76 / XI1305 + DG1000 / aarch64 / 6 轴
执行项：H11 测试后的 Studio 基线恢复
配置：configs/.h11_restore_config.ini
脚本：scripts/hardware_post_reboot_verify.py
原始输出：log/h11_restore_actual_20261207.out
```

生产执行（通过）：

- 计划 `studio 2.8.0 → 2.8.2` 为唯一 `READY`，其余五项 `SKIPPED`；
- Studio 安装完成，唯一一次重启，等待 65.9s；`boot_id`
  `6004b259-...` → `315f2345-...`；
- 重启后复检首次读版本因 servo code 10 失败，生产
  `VerificationService` 自动置高 CO0 并重试成功；
- 复检结果：studio `VERIFIED 2.8.2`；firmware `2.8.2`、servo
  `5.0.19`、end_io `3.1.7`、safe `5.6.15`、pwr `5.6.11` 均
  `SKIPPED` 且未变化；清理完成；批次 `SUCCESS`，耗时 135.0s。

测试台退出码 1 的原因（已修复）：

- 生产批次成功后，H11 脚本的 `co0-after-batch` 判失败。根因是重启后
  旧 SDK 连接已断开，但 `report_data` 仍返回最后一次缓存值（CO0=1）；
  脚本把它当成实际值，随后用断连连接写 0，`set_cgpio_digital` 返回
  `-1`，回读超时。
- 生产复检本身已把 CO0 恢复为 0；事后只读检查确认当前 `CO0=0`、
  `cgpio_module_status=0`、电机断使能。
- 已修复 `XArmCo0Controller._require_api()`：SDK 不再连接时抛
  `DeviceReadError`，让 `_observe_co0`/`_restore_co0` 改用新连接；
  新增断连 SDK 单元测试。该失败是测试台后置检查缺陷，不是生产升级或
  复检失败。

当前设备状态：

- Studio 已恢复到 `2.8.2`；
- `state=4`、`error_code=2`（急停 IO）、`mode=0`；
- CO0=0；电机断使能；未调用 `clean_error()`、未额外重启。

### 3.38 2026-12-07 H44 受控生产预检 CO0（通过）

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：192.168.1.76 / XI1305 + DG1000 / aarch64 / 6 轴
环境：固件 2.8.2；Studio 2.8.2；servo 5.0.19；end_io 3.1.7；
      safe 5.6.15；pwr 5.6.11；控制器 error_code=2，未使能
执行项：H44 生产预检 CO0 辅助
配置：configs/.h44_preflight_co0.ini（preflight_co0 = true）
脚本：scripts/hardware_preflight_co0.py
原始输出：log/h44_preflight_co0_script_20261207.out
```

实现（生产默认路径，显式开关）：

- `CommonConfig.preflight_co0` 默认 `false`；只有配置文件
  `common.preflight_co0 = true` 才启用（CLI 临时开关已于 v2.15 移除）；
- `PreflightService.build_plan()` 在该开关开启时：
  1. 连接并读架构；
  2. 置高 CO0（可逆数字输出）；
  3. 读身份并校验 SN/机型/控制器/架构；
  4. 把 CO0 拉低再拉高，重开 servo/end_io 版本窗口；
  5. 轮询读取六类版本（30s 上限）；
  6. 恢复 CO0 原值；恢复失败即预检失败；
  7. 再解析唯一包并生成计划；
- 计划 `warnings` 记录 `preflight CO0 assist enabled`；
- 不调用 `motion_enable`、`set_mode`、`set_state` 或任何运动接口；
- 未开启开关时 `build_plan()` 保持原只读行为，servo/end_io 不可读
  仍按原逻辑阻断。

真机结果：

- 身份：`XI130504F56A13` / `XI1305` / `DG100022050L01` / `DG1000` /
  aarch64 / 6 轴；
- 预检日志：`preflight CO0 assist enabled`；身份后 CO0 拉低/拉高；
  两次 `get_servo_version(1)` code 10 后第三次成功；随后读取六类版本；
- 计划：
  - firmware `2.8.2 = 2.8.2` → `SKIPPED`
  - studio `2.8.2 → 2.8.0` → `READY`（唯一包）
  - servo `5.0.19` → `SKIPPED`
  - end_io `3.1.7` → `SKIPPED`
  - safe `5.6.15` → `SKIPPED`
  - pwr `5.6.11` → `SKIPPED`
  - `requires_reboot=True`；
- 结束后 CO0=0、GPIO 模块状态 0；未获取设备锁、未上传、未安装、
  未烧写、未重启、未使能、未运动；
- 该探针退出码 `0`，JSON 中 `writes_performed=false`。

安全边界与规则说明：

- 这是对 `AGENTS.md` 第 2 条“身份/版本/包校验前不得写设备”的**显式、
  受控例外**：真机要求 CO0 在读取身份前就为高，身份读取后拉低再拉高
  才能读到 servo/end_io；
- 该例外仅限可逆 CO0 数字输出；架构先读，身份/SN/机型/控制器/版本/
  包校验仍全部完成，恢复失败或任一校验失败都不得进入模块写阶段；
- 默认关闭；不得把该开关设为默认，也不得在未告知操作员时开启。

判据：`preflight_co0=true`、计划六项完整、目标来自配置、唯一包解析、
CO0 恢复 0、无锁/上传/安装/烧写/重启/使能/运动。全部满足。

### 3.39 2026-12-07 H45 生产 preflight_co0 完整 run_upgrade 与恢复（通过）

```text
日期 / 执行人：2026-12-07 / 项目负责人
设备：192.168.1.76 / XI1305 + DG1000 / aarch64 / 6 轴
执行项：H45 生产 preflight_co0 全链路
升级配置：configs/.h44_preflight_co0.ini（preflight_co0 = true）
恢复配置：configs/.h11_restore_config.ini（当时用 CLI 开关 --allow-preflight-co0；
          该开关已于 v2.15 移除，现需在配置中设 preflight_co0 = true）
原始输出：log/h11_prod_co0_upgrade_20261207.out
          log/h11_prod_co0_restore_20261207.out
```

本条验证 H44 的显式开关已接入生产 `run_upgrade()` 全链路，不再依赖
测试台会话注入。

升级运行（生产 CLI）：

- 命令：`python upgrade.py --ip 192.168.1.76
  --config configs/.h44_preflight_co0.ini`；
- 预检日志出现 `preflight CO0 assist enabled`；身份
  `XI130504F56A13`；CO0 拉低/拉高后两次 code 10 重试成功，完成六类
  版本读取；
- 计划：firmware/servo/end_io/safe/pwr `SKIPPED`，studio
  `2.8.2 → 2.8.0` 为唯一 `READY`，唯一包，`requires_reboot=True`；
- 获取设备锁；Studio 上传 `163.6 MB`（9.1s）、安装脚本、关键文件
  校验，模块耗时 56.4s；其余五项跳过；
- **只重启一次**：`17:03:59` 下发，`17:06:06` 控制器重新就绪，
  等待 128.6s；
- 重启后复检首次读取因 servo code 10 失败，生产
  `VerificationService` 自动置高 CO0 并重试成功；
- 复检：studio `VERIFIED 2.8.0`；firmware `2.8.2`、servo `5.0.19`、
  end_io `3.1.7`、safe `5.6.15`、pwr `5.6.11` 均 `SKIPPED` 且未变化；
  CO0 恢复 0；
- 批次 `SUCCESS`，`1/1`，总耗时 195.6s，退出码 `0`。

恢复运行（生产 CLI；历史记录使用当时的 CLI 开关）：

- 命令（历史）：`python upgrade.py --ip 192.168.1.76
  --config configs/.h11_restore_config.ini --allow-preflight-co0`；
  `--allow-preflight-co0` 已于 v2.15 移除，现在等效做法是在该配置文件中
  设置 `common.preflight_co0 = true`；
- 生产预检同样通过 CO0 读取 servo/end_io；计划 studio
  `2.8.0 → 2.8.2` 为唯一 `READY`；
- Studio 安装耗时 56.3s；**只重启一次**：`17:07:25` 下发，
  `17:08:25` 重新就绪，等待 66.8s；
- 复检首次 code 10 后自动置高 CO0 重试；studio `VERIFIED 2.8.2`，
  其余五项未变化；CO0 恢复 0；
- 批次 `SUCCESS`，`1/1`，总耗时 143.5s，退出码 `0`。

结束后只读检查（`hardware_co0_enable_probe.py --preview-only`，未写
CO0、未使能）：

- `state=4`、`mode=0`、`error_code=0`、`warn_code=0`；
- CO0 `co0_configuring=0`、`co0_function=0`，GPIO 模块状态/错误码
  `0/0`；
- 电机 6 轴 `[false, false, false, false, false, false]`；
- firmware `2.8.2`、studio `2.8.2`、safe `5.6.15`、pwr `5.6.11`
  可读；servo/end_io 在未使能状态仍返回 code 10（符合预期）；
- 未调用 `clean_error()`、未额外重启、未使能、未运动。

判据：配置开关与 CLI 开关各验证一次；两次运行均使用生产 CLI、编排、
预检和复检；唯一 `READY` 模块安装、单次重启、复检 `VERIFIED`；CO0
恢复；批次 `SUCCESS` 且退出码 `0`；最终设备回到 Studio `2.8.2`、
CO0=0、电机断使能。全部满足。

## 4. 判定原则

- 任一写操作前，设备身份、SN、机型、控制器型号、架构、版本和包校验必须全部完成；
- 任一项未在真机执行，就不得在 README、发布说明或代码注释中写成"已验证"；
- 单元测试通过不改变本文件任何一行的状态；
- 失败后不自动恢复驱动/服务/重启，现场处理按平台步骤执行。

## 5. 只读联调脚本

`scripts/hardware_smoke.py` 只调用读取接口，不做任何写操作：

```bash
# 密码已固定在 infrastructure/ssh/credentials.py，无需环境变量
python scripts/hardware_smoke.py --ip 192.168.1.76

# 机器可读输出；同时尝试用真实包生成计划（只读）
python scripts/hardware_smoke.py --ip 192.168.1.76 --json --plan

# Studio 读取失败也视为失败（默认只作为诊断项）
python scripts/hardware_smoke.py --ip 192.168.1.76 --strict
```

退出码：`0` 必需项全部通过；`1` 有必需项失败；`2` 配置或依赖错误。
脚本不会获取设备锁（加锁会在 `/run` 写文件），也不会上传、重启或执行任何安装命令。

## 6. H6 设备锁联调脚本

`scripts/hardware_lock_smoke.py` 会写 `/run/xarm_upgrade.lock` 与 `/tmp` 暂存文件，
因此必须显式确认维护窗口：

```bash
python scripts/hardware_lock_smoke.py --ip 192.168.1.76 --allow-lock-write
python scripts/hardware_lock_smoke.py --ip 192.168.1.76 --allow-lock-write --json
```

安全前置：

- 缺少 `--allow-lock-write` 时直接返回 `2`，不连接设备；
- 连接后先检查初始锁，只要不是 `ABSENT` 就停止，不覆盖、不删除；
- 只清理脚本自己创建或伪造的锁；
- 不升级、不上传固件、不执行安装命令、不重启。

退出码：`0` 全部通过；`1` 有检查失败；`2` 配置、依赖或缺少授权参数。

## 7. H7 固件安装联调脚本

`scripts/hardware_firmware_upgrade.py` 把 H7 固化为"先只读预览、再显式授权安装"
的两阶段脚本。它复用生产 `run_upgrade()`，不在脚本里复制安装/重启/复检逻辑。

脚本默认读取仓库根目录 `configs/` 下的 `.h7_config.ini`（只启用 firmware、目标 `2.8.2`），
默认 IP 为 H7 测试台 `192.168.1.76`；两者都可用参数覆盖。

```bash
# 1. 只读预览：连接、识别、读版本、构建计划；不获取锁、不上传、不重启
python scripts/hardware_firmware_upgrade.py --preview-only

# 2. 实际安装：目标版本必须与配置中的 firmware 目标一致
python scripts/hardware_firmware_upgrade.py \
    --confirm-version 2.8.2 --allow-firmware-write

# 3. 显式指定测试台参数也可以
python scripts/hardware_firmware_upgrade.py \
    --ip 192.168.1.76 --config configs/.h7_config.ini --preview-only

# 4. 机器可读输出
python scripts/hardware_firmware_upgrade.py \
    --confirm-version 2.8.2 --allow-firmware-write --json
```

安全前置：

- 实际安装必须同时提供 `--allow-firmware-write` 与 `--confirm-version`；
  缺少任一参数时返回 `2`，不连接设备；
- `--confirm-version` 必须等于配置中的 `firmware` 目标版本，防止误用默认目标；
- 只在内存中把 `enabled_items` 收窄为 `firmware`，配置文件不修改；其它模块
  本轮不会执行；
- 预览为 `SKIPPED`（已是目标版本）时不执行任何写操作；
- 安装仍由生产编排执行：固定顺序、加锁、上传、安装、失败即停、最多一次
  重启、复检；不自动重试、不恢复驱动；
- 重启等待期间操作员必须完成急停释放与授权使能，否则复检会因读版本失败而
  `FAILED`；脚本不会自动使能或触发运动。

退出码：`0` 预览成功、无需升级或安装成功；`1` 设备/预检/安装/复检失败；
`2` 参数、配置、依赖或计划契约错误（未执行固件写操作）。

## 8. H8 Studio 安装联调脚本

`scripts/hardware_studio_upgrade.py` 把 H8 固化为“先只读预览、再显式授权安装”
的两阶段脚本。它复用生产 `run_upgrade()`，不在脚本里复制备份、安装、回滚、
重启或复检逻辑。

脚本默认读取仓库根目录 `configs/` 下的 `.h8_config.ini`（只启用 studio，目标由
`studio_xarm` 决定；当前测试配置为 `2.8.0`），默认 IP 为 H8 测试台
`192.168.1.76`；两者都可用参数覆盖。

```bash
# 1. 只读预览：连接、识别、读版本、构建计划；不获取锁、不上传、不重启
python scripts/hardware_studio_upgrade.py --preview-only

# 2. 实际安装：目标版本必须与配置中的 studio 目标一致
python scripts/hardware_studio_upgrade.py \
    --confirm-version 2.8.0 --allow-studio-write

# 3. 显式指定测试台参数也可以
python scripts/hardware_studio_upgrade.py \
    --ip 192.168.1.76 --config configs/.h8_config.ini --preview-only

# 4. 机器可读输出
python scripts/hardware_studio_upgrade.py \
    --confirm-version 2.8.0 --allow-studio-write --json
```

安全前置：

- 实际安装必须同时提供 `--allow-studio-write` 与 `--confirm-version`；
  缺少任一参数时返回 `2`，不连接设备；
- `--confirm-version` 必须等于配置中的 `studio` 目标版本，防止误用默认目标；
- 只在内存中把 `enabled_items` 收窄为 `studio`，配置文件不修改；其它模块
  本轮不会执行；
- 预览为 `SKIPPED`（已是目标版本）时不执行任何写操作；
- 安装仍由生产编排执行：固定顺序、加锁、上传、备份、安装、关键文件大小
  校验、写回 `release_config.json`、失败立即回滚、最多一次重启、复检；
- 安装阶段保留 `software-bak`；只有重启复检通过后，编排才调用
  `cleanup_after_verification()` 删除备份（H9）。复检失败时备份保留，不要
  手工删除这一唯一回滚点；
- 重启等待期间操作员必须完成急停释放与授权使能，否则复检会因读版本失败
  而 `FAILED`；脚本不会自动使能或触发运动。

2026-12-04 实装记录：项目负责人补充 `packages/studio/xarmstudio-aarch64-2.8.0.tar.gz`
后，`.h8_config.ini` 的目标改为 `2.8.0`。预览为 `READY`，实际安装完成，
重启后 `read_studio_version()` 返回 `2.8.0`；自动六类复检因机械臂未使能
（servo `status=3`、code 10）失败，脚本退出 `1`。人工使能后
`hardware_smoke.py --strict` 复检通过，六类版本全部可读且 Studio 为目标值；
H9 已通过生产 `cleanup_backup()` 删除备份。详见 §3.5、§3.6。

2026-12-04 首次 `--preview-only` 复跑：连接与身份读取成功（XS1305 + DG1000，
SDK 报告固件 `2.7.1`），但设备在 H7 重启后仍未使能，末端版本返回 `*.*.*`，
预检以 `DEVICE_READ_FAILED` 退出 `1`，零写操作。人工完成急停释放与授权使能
后重跑：六类版本全部可读（firmware `2.7.1`、studio `2.8.2`、servo 7×`5.0.19`、
end_io `3.1.7`、safe `5.6.15`、pwr `5.6.11`），Studio 计划 `SKIPPED`，退出 `0`，
零写操作。随后以实际安装参数（`--confirm-version 2.8.2 --allow-studio-write`）
复跑：主流程走到计划校验后记录 `write-skipped`，退出 `0`、
`writes_performed=false`，说明已达标设备不会被重新安装。上述三步验证了
授权前置、只读预览与跳过门槛；真实安装见上方实装记录和 §3.5，H9 备份清理
见 §3.6，失败回滚分支由 §3.7 的注入测试单独验证。

退出码：`0` 预览成功、无需升级或安装成功；`1` 设备/预检/安装/复检失败；
`2` 参数、配置、依赖或计划契约错误（未执行 Studio 写操作）。

## 9. H8 失败回滚注入脚本

`scripts/hardware_studio_rollback.py` 用可恢复的故障注入验证 Studio 安装器的
失败回滚分支。它把 `/home/uf/install_studio.sh` 预先建成目录，使生产安装器在
`backup_software` 之后、`run_install` 之前的 `upload_script` 步骤失败，从而
触发 `rm -rf software` → `mv software-bak software` → `chown`。

脚本默认读取 `configs/.h8_rollback_config.ini`（只启用 studio、目标 `2.8.2`），默认
IP `192.168.1.76`。

```bash
# 1. 只读预检：计划必须 READY，software-bak 与 install_studio.sh 必须不存在
python scripts/hardware_studio_rollback.py --preview-only

# 2. 实际注入并验证回滚
python scripts/hardware_studio_rollback.py \
    --confirm-version 2.8.2 --allow-rollback-test

# 3. 机器可读输出
python scripts/hardware_studio_rollback.py \
    --confirm-version 2.8.2 --allow-rollback-test --json
```

安全前置：

- 实际执行必须同时提供 `--allow-rollback-test` 与 `--confirm-version`；
  缺少任一参数时返回 `2`，不连接设备；
- 预检要求计划为 `READY`、`software-bak` 不存在、`install_studio.sh` 不存在；
- 只在内存中启用 studio；不修改配置文件；
- 失败后不自动重启、不自动恢复、不删除 `software-bak`；回滚失败时备份保留；
- 注入目录只用 `rmdir` 清理，不使用 `rm -rf`；
- 测试会停止 Studio 进程；完成后必须人工重启控制器，再跑只读 smoke。

退出码：`0` 回滚验证通过（或预览通过）；`1` 未按预期失败、回滚未恢复原文件、
清理失败或执行异常；`2` 参数、配置、预检或计划契约错误（未创建注入目录）。

## 10. H12 全部跳过路径联调脚本

`scripts/hardware_all_skipped.py` 把 H12 固化为只读脚本。它先用生产
`PreflightService` 构建计划，强制要求六项全部 `SKIPPED`；随后用与
`api.build_batch_manager()` 相同的生产组件运行批次，并把真实会话包进
只读代理：`acquire_upgrade_lock` / `upload_file` / `reboot` 一旦被调用就
记录并抛错，因此即使计划在预检之后发生变化，也不会进入写路径。

脚本默认读取 `configs/.h12_config.ini`（六项全部启用、目标等于当前版本），默认
IP `192.168.1.76`。

```bash
# 1. 只读预检：六项必须全部 SKIPPED，锁文件必须不存在
python scripts/hardware_all_skipped.py --preview-only

# 2. 执行全部跳过路径（只读；计划非全跳过时拒绝运行）
python scripts/hardware_all_skipped.py

# 3. 机器可读输出
python scripts/hardware_all_skipped.py --json
```

安全前置：

- 计划必须覆盖全部启用模块、目标与配置一致、状态全部 `SKIPPED`、
  `requires_reboot=false`；任一不满足返回 `2`，不调用生产批次；
- 批次开始前锁文件必须不存在，否则返回 `2`；
- 生产批次使用只读会话代理，写入口被阻断并记入报告；
- 批次前后各读一次内核 `boot_id` 与锁状态；`boot_id` 变化或锁残留判失败；
- 脚本不使能、不运动、不重启、不清理设备文件。

退出码：`0` 全部跳过路径符合预期；`1` 批次结果、环境或只读代理校验失败；
`2` 参数、配置、计划契约或预检错误（未调用生产批次）。

## 11. H18 Servo 单轴烧写联调脚本

`scripts/hardware_servo_single_axis.py` 用生产 `ControllerFlashTool` 只烧写
一个关节，用于在完整 7 轴路径之前验证 Boot 进入、Ymodem、驱动切换与
`ALL_SUCCEED_FLAG` 解析。生产 `ServoUpgrader` 不变，仍烧写 1..axis_count。

脚本默认读取 `configs/.h18_config.ini`（只启用 servo、目标 `5.0.18`，当前
`5.0.19`），默认 IP `192.168.1.76`、默认轴 1。

```bash
# 1. 只读预览：本地资源、身份、版本、计划与所选轴校验
python scripts/hardware_servo_single_axis.py --preview-only --axis 1

# 2. 实际单轴烧写（H23 恢复流程已确认；需操作员显式授权）
python scripts/hardware_servo_single_axis.py --axis 1 \
    --confirm-version 5.0.18 --allow-servo-write --ack-platform-recovery

# 3. 机器可读输出
python scripts/hardware_servo_single_axis.py --axis 1 \
    --confirm-version 5.0.18 --allow-servo-write --ack-platform-recovery --json
```

安全前置：

- 实际烧写必须同时提供 `--axis`、`--confirm-version`、`--allow-servo-write`
  与 `--ack-platform-recovery`；缺少任一参数返回 `2`，不连接设备；
- `--ack-platform-recovery` 是人工确认：已具备 H23 恢复条件——失败后由
  操作员手动重启控制器，控制器启动会自动恢复关节驱动与服务；仍不行再
  硬重启；它不是自动校验；
- 烧写前必须断使能：生产 `ControllerFlashTool` 会读取 SDK rich 上报的每个
  关节使能状态；任一轴使能、状态未知或读取失败都拒绝烧写，且不上传任何
  文件。预览的 `motor-enable-states` 显示 `enabled_axes` 非空时，请在控制器/
  Studio 中断使能并保持正常可读状态；**不要按急停**，急停会让
  `get_servo_version` 返回 code 10；
- 计划必须只有 servo、目标与配置一致、所选轴当前版本与目标不同；
- 实际流程：获取设备锁 → 单板 `ControllerFlashTool.flash()` →
  成功后按生产语义重启一次 → 复检所选轴版本，其它轴必须保持原版本；
- 烧写失败后不重试、不继续烧剩余关节、不自动重启；操作员手动重启控制器
  恢复驱动/服务，仍不行再硬重启；
- 成功后设备处于混合 servo 版本，应尽快执行完整 7 轴升级或把该轴烧回。

退出码：`0` 预览通过、无需烧写或单轴烧写并复检通过；`1` 设备/预检/烧写/
重启/复检失败；`2` 参数、配置、资源或计划契约错误（未执行烧写）。

2026-12-04 单轴实装记录：`--axis 1 --confirm-version 5.0.18` 执行成功，
`ALL_SUCCEED_FLAG:T`、Ymodem 完成、退出码 0、重启 57.7s 恢复。首次复检因
机械臂未使能返回 code 10，脚本退出 1；操作员授权使能后 strict smoke 通过：
axis 1=`5.0.18`，axis 2..7=`5.0.19`，其余模块未变。详见 §3.10。

## 12. H18 Servo 全轴烧写联调脚本

`scripts/hardware_servo_full_upgrade.py` 直接复用生产 `run_upgrade()`，
只启用 servo，按 `ServoUpgrader` 的 `1..axis_count` 顺序逐轴烧写；任一轴
失败立即停止，全部成功后最多重启一次并复检全部轴。它不复制锁、安装、
重启或复检逻辑。当模块判定为 `READY` 时，生产路径烧写**全部轴**，不做
同版本跳过；烧写前会强制校验机械臂断使能。

脚本默认读取 `configs/.h18_config.ini`（只启用 servo、目标 `5.0.18`），默认 IP
`192.168.1.76`。`configs/.h18_upgrade_config.ini` 是同一测试台的反向目标
（`5.0.19`），用于从 `5.0.18` 验证升级方向；复跑时显式传
`--config configs/.h18_upgrade_config.ini`。

```bash
# 1. 只读预览：本地资源、身份、版本、计划与轴清单
python scripts/hardware_servo_full_upgrade.py --preview-only

# 2. 实际全轴烧写（需操作员显式授权）
python scripts/hardware_servo_full_upgrade.py \
    --confirm-version 5.0.18 --allow-full-axis-write --ack-platform-recovery

# 3. 机器可读输出
python scripts/hardware_servo_full_upgrade.py \
    --confirm-version 5.0.18 --allow-full-axis-write \
    --ack-platform-recovery --json
```

安全前置：

- 实际烧写必须同时提供 `--confirm-version`、`--allow-full-axis-write` 与
  `--ack-platform-recovery`；缺少任一参数返回 `2`，不连接设备；
- 烧写前必须断使能：`ControllerFlashTool` 在上传前读取每个关节的使能
  状态；任一轴使能、状态未知或读取失败都拒绝烧写且不上传文件。预览的
  `motor-enable-states` 显示 `enabled_axes` 非空时，请在控制器/Studio 中
  断使能并保持正常可读状态；**不要按急停**，急停会让 `get_servo_version`
  返回 code 10；
- 预览必须确认计划只有 servo、目标一致、轴数覆盖设备 `axis_count`，并
  显示 `axes_to_flash`（固定 1..N）与 `motor-enable-states`；
- 失败后生产编排停止当前设备，不重试、不继续烧剩余轴、不自动重启；
  操作员手动重启控制器恢复驱动/服务，仍不行再硬重启（H23）；
- 重启窗口内需要完成急停释放与**授权使能**（Studio Enable），否则复检会因
  读版本失败（code 10）而 `FAILED`；工具不会自动使能或运动。

退出码：`0` 预览成功、无需升级或全轴安装并复检成功；`1` 设备/预检/烧写/
重启/复检失败；`2` 参数、配置、资源或计划契约错误（未执行烧写）。

2026-12-04 两次全轴运行均在第一个选中的轴失败（`ALL_SUCCEED_FLAG:F`，
约 19s）。项目负责人确认根因是机械臂仍处于使能状态，而非同版本重烧：
第二次运行已跳过 axis 1，axis 2 的正常降级仍然失败。生产工具推荐用
“按急停再松开”断使能，但本工具在预检阶段要重新读版本，因此需要**可读的
断使能状态**（在控制器/Studio 中断使能、保持 state 0；急停 state 4 会让
`get_servo_version` 返回 code 10）。修复见 v1.52 与 §3.13：移除同版本跳过，
`ControllerFlashTool` 在上传前强制校验断使能。§3.15 反例确认使能时门禁
拒绝且零写入；§3.16 以目标 `5.0.19` 完成全轴升级：7 轴全部烧写成功，
控制器重启，自动复检因使能时机失败、人工复检 7 轴全部 `5.0.19`。

## 13. H19 End IO（板号 9）烧写联调脚本

`scripts/hardware_end_io_upgrade.py` 直接复用生产 `run_upgrade()`，只启用
`end_io`，由生产 `EndIOUpgrader` → `ControllerFlashTool` 烧写 9 号板；成功后
最多重启一次并复检末端版本。它不复制锁、上传、烧写、重启或复检逻辑。

脚本默认读取 `configs/.h19_config.ini`（只启用 end_io、目标 `3.1.6`，当前
`3.1.7`），默认 IP `192.168.1.76`。

```bash
# 1. 只读预览：本地资源、身份、版本、计划与 Boot ID
python scripts/hardware_end_io_upgrade.py --preview-only

# 2. 实际烧写（需操作员显式授权）
python scripts/hardware_end_io_upgrade.py \
    --confirm-version 3.1.6 --allow-end-io-write --ack-platform-recovery

# 3. 机器可读输出
python scripts/hardware_end_io_upgrade.py \
    --confirm-version 3.1.6 --allow-end-io-write \
    --ack-platform-recovery --json
```

安全前置：

- 实际烧写必须同时提供 `--confirm-version`、`--allow-end-io-write` 与
  `--ack-platform-recovery`；缺少任一参数返回 `2`，不连接设备；
- 计划必须只有 end_io、目标与配置一致、状态为 `READY` 或 `SKIPPED`；
  `READY` 必须携带唯一包；
- 预览显示 `board_id=9`、`boot_id` 与 `boot_id_source`。Boot ID 由预检读到
  的**当前**末端版本决定：1.x → `AA 01`，2.x/3.x → `AA 09`；其它 major
  在预览阶段返回 `2`，不猜测默认值；
- 末端板烧写**不要求断使能**：断使能门禁只用于 Servo/关节（板号 1-7）。
  但预检需要读取版本，仍然**不要按急停**：急停 state 4 会让版本读取返回
  code 10；
- 失败后生产编排停止当前设备，不重试、不继续其它板、不自动重启；操作员
  手动重启控制器恢复驱动/服务，仍不行再硬重启（H23）；
- 成功后控制器重启一次并复检末端版本；重启窗口内需要完成急停释放与
  **授权使能**（Studio Enable），否则复检会因读版本失败（code 10）而
  `FAILED`；工具不会自动使能或运动。

退出码：`0` 预览成功、无需升级或烧写并复检成功；`1` 设备/预检/烧写/重启/
复检失败；`2` 参数、配置、资源或计划契约错误（未执行烧写）。

当前测试台只有新版末端板（3.x），`3.1.7 → 3.1.6` 的 Boot ID 9 路径已在
§3.18 真机验证；V1.x → Boot ID 1 需要另一块 V1.x 末端板，受 H40 阻塞。

## 14. H20 Safe（板号 10）/ PWR（板号 11）烧写联调脚本

`scripts/hardware_safe_pwr_upgrade.py` 直接复用生产 `run_upgrade()`，一次只
启用 `safe` 或 `pwr` 之一，由生产 `SafeUpgrader` / `PwrUpgrader` →
`ControllerFlashTool` 烧写对应板卡；成功后最多重启一次并复检该模块版本。
它不复制锁、上传、烧写、重启或复检逻辑。

配置文件按模块命名，不使用 H 编号：

- `configs/safe_config.ini`：只启用 safe，目标 `5.6.14`（当前 `5.6.15`）；
- `configs/pwr_config.ini`：只启用 pwr，目标 `5.5.4`（当前 `5.6.11`）。

```bash
# Safe：只读预览 / 实际烧写
python scripts/hardware_safe_pwr_upgrade.py --item safe --preview-only
python scripts/hardware_safe_pwr_upgrade.py --item safe \
    --confirm-version 5.6.14 --allow-safe-write --ack-platform-recovery

# PWR：只读预览 / 实际烧写
python scripts/hardware_safe_pwr_upgrade.py --item pwr --preview-only
python scripts/hardware_safe_pwr_upgrade.py --item pwr \
    --confirm-version 5.5.4 --allow-pwr-write --ack-platform-recovery
```

安全前置：

- 一次只烧一个模块；`--item` 必填，缺少时返回 `2`；
- 实际烧写必须同时提供 `--confirm-version`、匹配模块的写授权
  （`--allow-safe-write` / `--allow-pwr-write`）与 `--ack-platform-recovery`；
  使用另一个模块的授权参数会被拒绝；
- 计划必须只有指定模块、目标与配置一致、状态为 `READY` 或 `SKIPPED`；
  `READY` 必须携带唯一包；
- Safe/PWR 板烧写**不要求断使能**：断使能门禁只用于 Servo/关节
  （板号 1-7）。但预检需要读取版本，仍然**不要按急停**：急停 state 4
  会让版本读取返回 code 10；
- 失败后生产编排停止当前设备，不重试、不继续其它板、不自动重启；操作员
  手动重启控制器恢复驱动/服务，仍不行再硬重启（H23）；
- 成功后控制器重启一次并复检模块版本；重启窗口内需要完成急停释放与
  **授权使能**（Studio Enable），否则复检会因读版本失败（code 10）而
  `FAILED`；工具不会自动使能或运动。

退出码：`0` 预览成功、无需升级或烧写并复检成功；`1` 设备/预检/烧写/重启/
复检失败；`2` 参数、配置、资源或计划契约错误（未执行烧写）。

2026-12-04 只读预览通过：safe `5.6.15 → 5.6.14`（board 10，
`xArmSafeApp_V5.6.14_debug_20250805.bin`，48,948 bytes）；pwr
`5.6.11 → 5.5.4`（board 11，`xArmPwrApp_V5.5.4_debug_20220817.bin`，
36,388 bytes）。实际烧写结果见 §3.19、§3.20。

## 15. PWR 应急恢复脚本（跳过整包版本预检）

`scripts/hardware_pwr_recovery.py` 是**应急路径**，不是正常升级入口。当
PWR 降级导致控制器停在 not ready、`PreflightService` 无法读取 servo/safe/pwr
版本时，用生产 `ControllerFlashTool` 直接烧写 11 号板。

```bash
# 只读预览：身份、架构、末端版本、PWR 包唯一匹配与 SHA256
python scripts/hardware_pwr_recovery.py --preview-only

# 应急恢复：必须同时确认写授权与“跳过预检”声明
python scripts/hardware_pwr_recovery.py \
    --confirm-version 5.6.11 \
    --allow-pwr-recovery-write --ack-preflight-bypass
```

安全前置：

- 只烧 11 号板；不改 Safe/End IO/Servo；
- 仍校验设备身份、控制器型号、架构、PWR 包唯一匹配与 SHA256；
- 跳过的是 `PreflightService` 的整包版本读取。PWR 当前版本使用生产批次
  最后确认的 `5.5.4` 做 major 校验，不是实时读取值；
- 实际执行必须同时提供 `--allow-pwr-recovery-write` 与
  `--ack-preflight-bypass`；缺少任一参数返回 `2`，不连接设备；
- 失败即停，不重试、不自动恢复；操作员按 H23 处理；
- 成功后重启一次并等待重连；仍需操作员释放急停/使能后做六类版本只读复检。

退出码：`0` 预览通过或烧写并重启成功；`1` 连接/烧写/重启失败；`2` 参数、
配置、包校验或授权错误（未执行烧写）。

本次使用记录见 §3.21。

## 16. XI1305 临时兼容（allow_arm_models）

> 2026-12-10 更新：XI1305 已随 XF/XI/XS 1305 一起升为正式支持；本节保留
> 当时的临时兼容记录，`allow_arm_models` 当前仅为未来机型预留。

2026-12-07 实机以 **XI1305 / 6 轴**出现（SN `XI130504F56A13`，
`axis=6`、`device_type=6`）。正常升级门禁只允许 `XS1305 + DG1000`，因此
`hardware_smoke --plan` 在 `build_plan` 阶段返回
`DEVICE_IDENTITY_INVALID`。为临时测试增加的兼容方式：

```ini
[common]
allow_arm_models = XI1305
```

诊断脚本仍保留自己的同名参数：

```bash
python scripts/hardware_smoke.py --ip 192.168.1.76 --plan --allow-arm-model XI1305
```

主 CLI 的 `--allow-arm-model` 已于 v2.15 移除；生产路径只能通过配置文件
`allow_arm_models` 开启。

范围与边界：

- 只放宽 `ensure_upgrade_supported()` 的机型门禁；SN 格式/代际、SN→轴数
  交叉校验、控制器 SN/型号、架构、版本、包、跨 major 与设备锁全部保留；
- 计划 `warnings` 记录：`arm model XI1305 is allowed by explicit
  allow_arm_models; official support remains XS1305 + DG1000`；
- 默认不启用；`allow_arm_models` 只接受已识别的 1305 机型；
- **2026-12-10 更新**：XI1305 已随 XF/XI/XS 一起升为正式支持；H11 生产
  `run_upgrade()` 已有 Studio 写路径记录。本节保留当时的临时兼容结论。

2026-12-07 只读验证（零写入）：

- `hardware_smoke --plan --allow-arm-model XI1305` 通过；
- 计划：firmware SKIPPED、studio READY、servo SKIPPED、end_io SKIPPED、
  safe READY、pwr SKIPPED；
- H18 全轴预览：`servo READY 5.0.19 → 5.0.18`，
  `axes_to_flash=[1,2,3,4,5,6]`，证明按 6 轴处理；
- 未执行任何锁、上传、烧写或重启。

## 17. H21 真实 flash.py 输出解析探针

`scripts/hardware_flash_output_probe.py` 用真实 `flash.py` 的空 servo 列表
路径验证结果判定，不烧写设备。

```bash
python scripts/hardware_flash_output_probe.py --ip 192.168.1.76 \
    --allow-output-probe --json
```

执行内容：

1. 只读连接，读取架构与身份，要求 `aarch64`；
2. `test -f /home/uf/joint_lite6_flash_tool/flash.py`；缺失即失败，
   不自动上传烧写工具；
3. 远端执行
   `flash_joint_firmware(<axis_count>, [])`，并开启 INFO 日志；
4. `evaluate_flash_output()` 判定退出码、`ALL_SUCCEED_FLAG` 与
   `SINGLE_SUCCEED_FLAG`。

安全边界：

- `servo_ids` 为空时 `flash.py` 在驱动切换前返回，不 kill 服务、不
  `rmmod`/`insmod`、不 `chmod`、不打开串口、不烧写、不重启；
- 本脚本不获取设备锁、不上传、不使能；
- 缺少 `--allow-output-probe` 时返回 `2`，不连接设备。

退出码：`0` 探针与判定均符合预期；`1` 连接/读取/判定失败；`2` 参数、
配置或依赖错误。

真机结果见 §3.27。

## 18. H25 板号范围探针

`scripts/hardware_board_scope_probe.py` 验证板号 8/12 在远端 I/O 之前被
`ControllerFlashTool` 拒绝。

```bash
python scripts/hardware_board_scope_probe.py --ip 192.168.1.76 \
    --allow-scope-probe --json
```

执行内容：

1. 只读连接，读取架构与身份；
2. 用 `NoIoSession` 代理包住真实会话，阻断 `execute_command`、
   `upload_file` 与 `read_motor_enable_states`；
3. 对 `[8]`、`[12]`、`[1, 8]` 分别调用生产 `ControllerFlashTool.flash()`；
4. 要求每个用例在 `check_boards` 返回 `FLASH_PROTOCOL_FAILED`，且远端
   命令、上传、电机读取次数均为 0。

安全边界：

- 不获取设备锁、不上传、不烧写、不使能、不重启；
- 缺少 `--allow-scope-probe` 时返回 `2`，不连接设备。

退出码：`0` 全部拒绝且零远端 I/O；`1` 连接/读取或拒绝行为不符；`2`
参数、配置或依赖错误。

真机结果见 §3.29。

## 19. H26 上传中断注入脚本

`scripts/hardware_upload_interrupt.py` 在真实 SSH/SFTP 上传过程中注入中断，
验证安装器停止且不重启。

```bash
python scripts/hardware_upload_interrupt.py --ip 192.168.1.76 \
    --allow-interrupt-test --json
```

执行内容：

1. 正常会话连接并读取架构/身份，确认测试专用远端路径不存在；
2. 正常会话获取设备锁；
3. 故障会话使用 `InterruptingTransport` 包装真实
   `ParamikoSshTransport`；
4. `sftp.put` 进度到 `--abort-fraction`（默认 0.25）时抛错并关闭连接；
5. 确认安装报告为 `TRANSFER_FAILED`，没有 `upload_script`/`run_install`；
6. 正常会话检查安装日志未变、删除测试残包与脚本，最后释放锁。

安全边界：

- 只使用测试专用远端名，不覆盖生产临时文件；
- 注入后阻断所有远端命令，安装脚本不可能执行；
- 缺少 `--allow-interrupt-test` 时返回 `2`，不连接设备；
- 测试会写入部分临时包，随后删除；不会安装、使能或重启。

退出码：`0` 全部判据通过；`1` 注入或检查失败；`2` 参数、配置、依赖或
授权错误。

真机结果见 §3.30。

## 20. H27 命令执行中断注入脚本

`scripts/hardware_command_interrupt.py` 验证命令执行中的超时/断连只产生
稳定的 `RemoteCommandError`。

```bash
python scripts/hardware_command_interrupt.py --ip 192.168.1.76 \
    --allow-command-interrupt-test --json
```

执行内容：

1. 连接真实设备，读取架构与身份；
2. `timeout` 用例：执行 `sleep 30`，命令超时 1s；
3. `drop` 用例：执行 `sleep 30`，0.5s 后由测试包装器关闭底层 SSH；
4. 两个用例都必须抛 `RemoteCommandError`，错误码
   `REMOTE_COMMAND_FAILED`；
5. 用新会话确认设备仍可连接、架构可读。

安全边界：

- 只执行 `sleep`，不写设备、不获取锁、不安装、不烧写、不重启；
- 缺少 `--allow-command-interrupt-test` 时返回 `2`，不连接设备。

退出码：`0` 两个用例均可判定且设备仍可达；`1` 任一检查失败；`2` 参数、
配置、依赖或授权错误。

真机结果见 §3.31。

## 21. H28 重启等待中断注入脚本

`scripts/hardware_reboot_wait_interrupt.py` 验证重启后的等待阶段网络中断
只记失败、不重复重启。

```bash
python scripts/hardware_reboot_wait_interrupt.py --ip 192.168.1.76 \
    --allow-reboot-wait-interrupt
```

执行内容：

1. 连接真实设备，校验 aarch64、身份与全部轴断使能；任一不满足即拒绝；
2. 记录重启前 `boot_id`、journal 启动列表与 `auth.log` 重启计数；
3. 通过包装会话下发一次真实 `sudo reboot`；
4. 等待阶段注入客户端网络中断（0.5s 后 `wait_until_ready()` 抛
   `ConnectionError`），确认 `RebootService` 返回失败且只等待一次；
5. 轮询 SSH 端口关闭，确认设备进入重启；
6. 不重发重启；用新会话等待设备自行恢复，读取重启后的 `boot_id`、
   journal 启动列表与架构；
7. 以 journal 新增启动数必须为 1 判定“没有重复重启”；`auth.log` 只作
   后备证据。

安全边界：

- 必须显式传 `--allow-reboot-wait-interrupt`；
- 重启前必须完成架构、身份与断使能检查；
- 只发送一次 `sudo reboot`，不升级、不上传、不烧写、不使能、不运动；
- 网络中断只在客户端模拟，不修改设备网络配置；
- 恢复后只执行只读命令（`cat`、`journalctl`、`grep`）。

退出码：`0` 全部判据通过；`1` 任一检查失败；`2` 参数、配置、依赖或授权错误。

真机结果见 §3.32。

## 22. H29 磁盘不足注入脚本

`scripts/hardware_disk_full.py` 验证控制器磁盘不足时上传失败、不进入安装。

```bash
python scripts/hardware_disk_full.py --ip 192.168.1.76 \
    --allow-disk-full-test
```

执行内容：

1. 连接真实设备，校验 aarch64 与身份；
2. 预检 `/dev/full` 是字符设备、可写，并用 `dd` 确认写入返回
   `No space left on device`；
3. 确认测试脚本与设备锁都不存在；
4. 获取设备锁，把安装器远端工作目录临时指向 `/dev`、包名改为 `full`；
5. 用真实固件包走真实 SFTP 上传，预期内核返回 ENOSPC；
6. 校验安装报告为 `TRANSFER_FAILED`、步骤只有 `check_package`，没有
   `upload_script` / `run_install`；
7. 恢复安装器模块常量、释放设备锁，复核安装日志未变化、测试脚本不存在、
   `/dev/full` 仍在。

安全边界：

- 必须显式传 `--allow-disk-full-test`；
- 不填满控制器真实分区；`/dev/full` 只丢弃写入；
- 安装器包装器只允许清理命令，`chmod` 与安装脚本即使被意外调用也会被
  阻断；
- 不烧写、不使能、不重启。

退出码：`0` 全部判据通过；`1` 任一检查失败；`2` 参数、配置、依赖或授权错误。

真机结果见 §3.33。

## 23. H30 包损坏探针

`scripts/hardware_corrupt_package.py` 验证坏包在连接设备前被本地预检
阻断，并记录 SHA256 防篡改的现有边界（与生产工具一致：只报告、不拦截）。

```bash
python scripts/hardware_corrupt_package.py --ip 192.168.1.76 \
    --allow-package-integrity-test
```

执行内容：

1. 在临时目录复制真实固件包，生成 64 bytes 的截断副本；
2. 用只启用固件的临时配置执行真实 CLI `--check`、
   `validate_local_resources()` 与 `run_upgrade()`；后者用 `SpyFactory`
   记录并拒绝任何 `open()`；
3. 重新打包并给控制器二进制追加 1 byte，生成结构合法、SHA256 已变的
   副本，作为行为记录；
4. 再次执行本地预检、生产 `PackageValidator` 与 `run_upgrade()`；
5. 输出两个 SHA256 与逐项判据。

安全边界：

- 不连接设备：SpyFactory 记录连接尝试后立即抛错，真实设备零 I/O；
- 不获取锁、不上传、不安装、不烧写、不重启；
- 只读真实发布包，所有修改都写入临时副本并在结束时删除；
- 必须显式传 `--allow-package-integrity-test`。

退出码：`0` 截断坏包被本地预检阻断且未连接设备；`1` 任一检查失败；
`2` 参数、配置、依赖或授权错误。

真机结果见 §3.34。
