# HARDWARE_TESTS.md — 真机核验执行表

> 本文件只记录**真机**核验项。Mock、单元测试、脚本沙箱预演只能证明"代码按预期串联"，不能替代本文件的任何一项。
> 状态约定：`[ ]` 未执行 / `[~]` 已执行但有未通过项 / `[x]` 通过 / `[!]` 阻塞（缺条件或平台资料）。

## 0. 安全前置

执行 L1 及以上任何项目前，必须同时满足：

1. 维护窗口已批准；
2. 机械臂处于安全姿态，急停**已释放**，但升级期间不得使能运动；
3. 现场无其它工具或人员操作同一控制器；
4. 平台/硬件团队已给出**失败恢复步骤**（至少覆盖：驱动已切换、控制器服务已停止的现场）；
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

**结论：XS1305 的只读路径已通过 L0；H6–H9、H12 已验证设备锁、固件/Studio
写路径与全部跳过路径；驱动烧写与失败恢复仍未验证，H11 自动复检仍受重启后
使能窗口影响。**

---

## L0 只读联调

| 编号 | 状态 | 验证内容 | 代码位置 | 前置 | 通过判据 |
|---|---|---|---|---|---|
| H1 | [x] | SSH 认证两条密码分支与 18330 选路 | `devices/dg1000/session.py:251` | 新/老固件各一台或可切换密码 | 两种密码都能连；密码来源为 `credentials.py` 的固定值，不读环境变量 |
| H2 | [x] | `uname -m` 与 18330 交叉校验 | `session.py:355` | aarch64 控制器 | 返回 `AARCH64`；矛盾时 `ARCHITECTURE_MISMATCH` |
| H3 | [x] | 身份读取（SN/机型/控制器 SN/轴数/`device_type`） | `session.py:379` | **XS1305 实机** | 字段与铭牌一致；XS1303 必须被代际规则阻断 |
| H4 | [x] | 六类版本读取（含 Studio WebSocket、逐轴） | `session.py:404` | 急停释放、授权使能 | 六项均可解析；`*.*.*` 不当有效值 |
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
| H10 | [x] | 单次整机重启 + 重连等待 | `session.py:481`、`session.py:532` | 只重启一次；`reboot_wait_s` 内恢复；未恢复记 `FAILED` |
| H11 | [~] | 重启后六类版本复检 | `application/verification_service.py:29` | 安装项等于目标；跳过项未变；禁用项只记录 |
| H12 | [x] | 全部跳过路径 | `application/upgrade_orchestrator.py:69`、`scripts/hardware_all_skipped.py`（§10） | `NO_UPGRADE_REQUIRED`，不获取锁、不重启 |
| H13 | [ ] | Ctrl+C 四个安全边界 | `cli.py`、`application/cancellation_service.py` | 烧写不被强杀；当前模块结束后停止；不重启；记 `STOPPED` |
| H14 | [ ] | 多 IP 串行 + 单台失败继续 | `application/batch_manager.py` | 时间线不重叠；下一台重新建会话、重新读版本 |
| H15 | [ ] | 重跑：重连、重识别、重读版本、重生成计划 | `api.py` | 达到目标的模块跳过；不按旧状态续烧 |
| H16 | [ ] | 退出码与汇总 | `exit_codes.py`、`cli.py` | 成功/无需升级 `0`；失败/阻断/停止 `1`；配置/资源 `2` |
| H17 | [ ] | 真实并发锁冲突 | `devices/lock.py` | 第二个客户端 `DEVICE_BUSY`；不删锁 |

H7/H10 已在 2026-12-04 用 XS1305 从 2.8.2 降级到 2.7.1 验证；H11 的自动化复检因重启后机械臂未使能而失败，人工使能后六类版本全部可读。详见 §3.4。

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
| H18 | [ ] | Servo 逐轴烧写（1..N），同一时间一轴 | `upgrades/drivers/servo/upgrader.py`、`upgrades/drivers/flash_tool.py:163` | 每轴各执行一次；轴号与日志一致；失败即停 |
| H19 | [ ] | End IO 板号 9：Boot ID 1 与 9 | `flash_tool.py`、`DRIVER_FLASH.md §5` | V1.x → `AA 01`；2.x/3.x → `AA 09`；都能进入 Boot |
| H20 | [ ] | Safe 板 10 / PWR 板 11 | `upgrades/drivers/safe`、`pwr` | 成功标记 `ALL_SUCCEED_FLAG:T`；复检版本正确 |
| H21 | [ ] | 真实输出解析（stdout/stderr、`SINGLE_SUCCEED_FLAG`） | `upgrades/drivers/flash_tool.py` | 退出码 0 但标记 F 仍判失败 |
| H22 | [ ] | 驱动切换：kill → `rmmod` → `insmod` → `chmod` | 归档内 `flash.py`（客户端只调用） | `.ko` 成功加载；服务按预期停止/恢复 |
| H23 | [!] | 烧写失败后的现场与人工恢复 | `flash_tool.py` | **阻塞：平台恢复流程未提供** |
| H24 | [ ] | `flash_retry=0`：失败不自动重试 | `flash_tool.py` | 失败板只调用一次 |
| H25 | [ ] | 板号 8/12 不在范围 | `flash_tool.py` | 请求被拒绝且不执行命令 |

**H23 未解除前，不做任何可能走到驱动烧写失败路径的测试。**

---

## L3 故障注入（实验室/专门安全环境）

| 编号 | 状态 | 故障 | 验证点 |
|---|---|---|---|
| H26 | [ ] | 上传中网络中断 | 传输失败、不执行安装、不重启 |
| H27 | [ ] | 执行命令中网络中断 | 超时、结果可判定 |
| H28 | [ ] | 重启等待中网络中断 | 记 `FAILED`，不重复重启 |
| H29 | [ ] | 控制器磁盘不足 | 上传/解压失败，不进入烧写 |
| H30 | [ ] | 包损坏 / SHA256 不匹配 | 本地预检阻断，不连接设备 |
| H31 | [ ] | 安装脚本返回非零 | 记失败，不重启 |
| H32 | [ ] | Studio 回滚失败 | `STUDIO_ROLLBACK_FAILED`，标记半安装 |
| H33 | [ ] | MCU 未进入 Boot / Ymodem 异常 | 结果判失败，标记人工检查 |
| H34 | [ ] | 控制器断电 | 专门环境；重连后重新识别 |
| H35 | [ ] | 锁进程退出 / PID 复用 / 锁损坏 | `STALE` 不自动删；`UNREADABLE` 阻断 |
| H36 | [ ] | `sudo reboot` 失败或设备不返回 | `FAILED`，不重试重启 |
| H37 | [ ] | 连错 IP / 身份不一致 | `BLOCKED`，零写操作 |
| H38 | [ ] | 烧写报成功但版本未变 | 复检 `FAILED`，不报告成功 |

---

## L4 型号与环境矩阵

| 编号 | 状态 | 项目 | 说明 |
|---|---|---|---|
| H39 | [ ] | XS1305 + DG1000 目标组合 | XS1305 已通过 L0、H6、H7、H8、H9、H12（2026-12-04）；驱动烧写等写路径与全矩阵仍未验证 |
| H40 | [ ] | 末端板 V1.x 与新版各一块 | H19 的前置 |
| H41 | [ ] | x86 路径 | 明确不在初版范围，不验证 |
| H42 | [ ] | 新/老固件代际差异 | 覆盖密码、Studio、端口差异 |

---

## 2. 阻塞项

| 阻塞 | 影响 |
|---|---|
| 平台恢复流程未提供 | H23、H33，以及任何失败路径的驱动烧写测试 |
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
偏差与风险：该机不在支持范围，不能用于验证 DG1000 的身份/版本/升级；上述失败是预期阻断。与 XS1303 相同，非 XS1305 + DG1000 组合一律不得进入升级。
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

脚本默认读取仓库根目录的 `.h7_config.ini`（只启用 firmware、目标 `2.8.2`），
默认 IP 为 H7 测试台 `192.168.1.76`；两者都可用参数覆盖。

```bash
# 1. 只读预览：连接、识别、读版本、构建计划；不获取锁、不上传、不重启
python scripts/hardware_firmware_upgrade.py --preview-only

# 2. 实际安装：目标版本必须与配置中的 firmware 目标一致
python scripts/hardware_firmware_upgrade.py \
    --confirm-version 2.8.2 --allow-firmware-write

# 3. 显式指定测试台参数也可以
python scripts/hardware_firmware_upgrade.py \
    --ip 192.168.1.76 --config .h7_config.ini --preview-only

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

脚本默认读取仓库根目录的 `.h8_config.ini`（只启用 studio，目标由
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
    --ip 192.168.1.76 --config .h8_config.ini --preview-only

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

脚本默认读取 `.h8_rollback_config.ini`（只启用 studio、目标 `2.8.2`），默认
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
`api._build_batch_manager()` 相同的生产组件运行批次，并把真实会话包进
只读代理：`acquire_upgrade_lock` / `upload_file` / `reboot` 一旦被调用就
记录并抛错，因此即使计划在预检之后发生变化，也不会进入写路径。

脚本默认读取 `.h12_config.ini`（六项全部启用、目标等于当前版本），默认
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
