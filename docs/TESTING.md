# TESTING.md — 测试策略与客户验收

## 1. 测试层级

### 单元测试

覆盖：
- IP 文件解析、去重和顺序保持。
- SN 格式、机型前缀和控制器型号校验。
- 版本规范化、major 比较、升级/降级判断。
- 包精确匹配、零匹配和多匹配。
- 固定升级顺序和模块启停。
- 状态机合法转换。
- 退出码映射。
- 日志脱敏。
- 安全解包路径检查。

### 集成测试

使用 SSH、SDK、命令执行和串口协议 Mock：
- 连接超时、断连、认证失败。
- 文件上传失败和远端磁盘不足。
- 固件/Studio 安装成功、失败和回滚。
- 驱动 Boot 超时、错误响应、Ymodem 中断。
- 设备锁冲突和异常残留锁。
- Ctrl+C 在不同安全边界到达。
- 单设备失败后批次继续下一台。
- 任一失败/中断不触发整机重启。

### 硬件测试

执行表见 `docs/HARDWARE_TESTS.md`（H1–H42）。只读联调可用
`python scripts/hardware_smoke.py --ip <IP>`；脚本不获取设备锁、不上传、
不执行命令、不重启。H6 设备锁联调用
`python scripts/hardware_lock_smoke.py --ip <IP> --allow-lock-write`，
必须在维护窗口执行；脚本会先确认初始锁为 `ABSENT`，且只清理自己写入的锁。
H7 固件安装用 `python scripts/hardware_firmware_upgrade.py --preview-only`
先做只读预览（默认读取 `configs/.h7_config.ini`、默认 IP `192.168.1.76`）；实际安装
必须再加 `--confirm-version <目标> --allow-firmware-write`，目标必须与配置
一致。脚本只在内存中启用 firmware，复用生产编排完成加锁、上传、安装、
最多一次重启和复检。
H8 Studio 安装用 `python scripts/hardware_studio_upgrade.py --preview-only`
先做只读预览（默认读取 `configs/.h8_config.ini`、默认 IP 同上）；实际安装必须再加
`--confirm-version <目标> --allow-studio-write`。脚本只在内存中启用 studio，
复用生产编排完成备份、安装、回滚、最多一次重启、复检与备份清理。现场
Studio 已是配置目标时会判定 `SKIPPED`，实际写测试需要同 major 的其它版本包。
H8 失败回滚用 `python scripts/hardware_studio_rollback.py --preview-only`
预检（默认读取 `configs/.h8_rollback_config.ini`）；实际注入必须再加
`--confirm-version <目标> --allow-rollback-test`。脚本把远端的
`install_studio.sh` 建成目录，使备份后的脚本上传失败并触发生产回滚；不会
自动重启，测试后需人工重启并跑 strict smoke。
H12 全部跳过路径用 `python scripts/hardware_all_skipped.py`（默认读取
`configs/.h12_config.ini`、默认 IP `192.168.1.76`）。六项目标必须等于当前版本；
脚本先用只读预检确认计划全部 `SKIPPED`，再用只读会话代理运行生产批次，
要求 `NO_UPGRADE_REQUIRED`、退出码 `0`、`boot_id` 不变、锁文件不存在，
并确认 `acquire_upgrade_lock` / `upload_file` / `reboot` 均未被调用。
H18 Servo 单轴烧写用 `python scripts/hardware_servo_single_axis.py
--preview-only --axis 1` 先做只读预览（默认读取 `configs/.h18_config.ini`、默认 IP
`192.168.1.76`、目标 `5.0.18`）。实际烧写必须同时提供 `--axis`、
`--confirm-version 5.0.18`、`--allow-servo-write` 与
`--ack-platform-recovery`；脚本只用生产 `ControllerFlashTool` 烧 1 轴。
烧写器在上传前读取关节使能状态，任一轴仍使能即拒绝（不写设备）；需要在
控制器/Studio 中做**可读的断使能**（state 0、motion enable off），不要按
急停，急停会让 `get_servo_version` 返回 code 10。
成功后重启一次并复检所选轴，其它轴必须保持原版本；失败即停、不继续烧
剩余关节、不自动重启，由操作员手动重启控制器恢复驱动/服务，仍不行再硬重启。
H18 全轴升级用 `python scripts/hardware_servo_full_upgrade.py --preview-only`
预览（同一 `configs/.h18_config.ini`）；实际执行必须再加 `--confirm-version 5.0.18`、
`--allow-full-axis-write` 与 `--ack-platform-recovery`。脚本复用生产
`run_upgrade()`，模块为 `READY` 时按 `1..axis_count` 烧写全部关节，不做
同版本跳过；烧写前同样强制校验断使能（可读状态，state 0；不要按急停）。
成功后才重启一次并复检全部轴，
失败即停且不继续烧剩余轴。预览显示 `motor-enable-states`，用于授权前
确认机械臂是否已断使能。
H19 End IO（板号 9）烧写用 `python scripts/hardware_end_io_upgrade.py
--preview-only` 先做只读预览（默认读取 `configs/.h19_config.ini`、目标
`3.1.6`、默认 IP `192.168.1.76`）；实际烧写必须再加 `--confirm-version
3.1.6`、`--allow-end-io-write` 与 `--ack-platform-recovery`。预览显示
`board_id=9`、`boot_id` 与来源版本：1.x → `AA 01`，2.x/3.x → `AA 09`，
其它 major 直接阻断。末端板烧写**不要求断使能**（该门禁只用于 Servo/
关节）；预检仍需版本可读，不要按急停。成功后重启一次并复检末端版本，
失败即停、由操作员手动重启恢复（H23）。
H20 Safe/PWR 烧写用 `python scripts/hardware_safe_pwr_upgrade.py --item
safe|pwr --preview-only` 先做只读预览（配置按模块命名：
`configs/safe_config.ini` 目标 `5.6.14`、`configs/pwr_config.ini` 目标
`5.5.4`，默认 IP `192.168.1.76`）；实际烧写必须再加
`--confirm-version <目标>`、匹配模块的 `--allow-safe-write` /
`--allow-pwr-write` 与 `--ack-platform-recovery`。一次只烧一个模块；Safe/PWR
不要求断使能（门禁只用于 Servo），但预检仍需版本可读，不要按急停。成功后
重启一次并复检模块版本，失败即停、由操作员手动重启恢复（H23）。
Safe 与 PWR 属于同一电源管理固件族，平台建议保持次版本（`major.minor`）
相同；预检会对升级后的生效版本做比对，不一致只写 `warnings`（当前不阻断，
根因与是否升级为门禁待平台确认）。

至少覆盖：
- XF1305 / XI1305 / XS1305 + DG1000 正式支持组合（2026-12-10 客户确认）。
- 每种驱动板实际硬件版本。
- 关节逐轴烧写和轴号记录。
- 末端板 V1.x / 新版 Boot ID 兼容。
- ARM 与 x86 架构（若两者均纳入交付）。
- 升级、降级、同版本跳过。
- 驱动板烧写前断使能校验（仅 Servo/关节板 1-7）：任一轴使能时拒绝且不写设备。
- Safe/PWR 次版本一致性提示：升级后生效版本的 `major.minor` 不一致时产生
  `warnings`，不阻断写操作。
- Ctrl+C 四个安全边界：预检/加锁前、模块之间、烧写中、重启前；远端烧写不被
  强杀，当前模块结束后停止，不重启，设备记 `STOPPED`。
- 三种 1305 机型均需覆盖身份/轴数、六类版本、选包与写路径；`allow_arm_models`
  仅保留给未来机型，SN/控制器/架构/版本/包校验仍执行。
- 控制器重启后六类版本复检。
- 失败恢复与人工恢复流程。

## 2. 故障注入

必须验证：
- 网络在上传/执行/复检时中断。
- 控制器空间不足。
- 包损坏或 SHA256 不匹配。
- 安装脚本返回非零。
- Studio 回滚失败。
- MCU 未进入 Boot。
- Ymodem ACK 丢失、NAK、超时和 CAN。
- 控制器断电（仅在专门安全测试环境）。
- Ctrl+C 在每个可取消步骤触发。
- 设备端锁持有进程已退出、PID 重用或锁状态不明。

## 3. 验收场景

1. 单 IP、六类模块全部升级成功。
2. 多 IP 严格串行，日志时间线证明前一台结束后才开始下一台。
3. 部分模块已是目标版本，只升级不匹配模块。
4. 同 major 降级成功（需客户允许）。
5. 跨 major 被拦截且未执行任何写操作。
6. SN、型号、架构或包不匹配时阻断。
7. 任一模块失败后当前设备停止、不整机重启，下一 IP 继续。
8. Ctrl+C 后不启动后续 IP，未完成设备不整机重启。
9. 所有模块跳过时不重启。
10. 全部安装成功后控制器整机只重启一次，复检版本全部匹配。
11. 重跑时根据实时版本跳过已达目标项。
12. 同 IP 并发任务被设备锁阻断（对遵守锁协议的客户端）。

## 4. 日志验收

日志至少记录：
- 时间、级别、IP、模块。
- 设备 SN、机型、控制器 SN（必要时脱敏）。
- 模块前版本、目标版本、复检版本。
- 阶段、进度、耗时。
- 关节编号/板号、步骤、重试次数。
- 错误码、异常原因、设备最终状态和批次汇总。

禁止记录密码、私钥、Token 等凭证。

## 5. 发布门禁

- 所有单元测试通过。
- 关键集成测试通过。
- 目标硬件测试记录可追溯。
- 所有协议待确认项已关闭，或明确列为未支持能力。
- 客户验收报告签字确认。
