# DRIVER_FLASH.md — 驱动板烧写流程与协议约束

> 本文记录需求描述的流程，不等同于完整协议规范。CRC16 参数、帧字段含义、Boot 时序容差、Ymodem 变体及恢复策略必须由硬件团队确认后实现。

## 0. 已从现有工具代码核实的事实（v1.1 新增）

来源：`tools/arm_tool.tar.gz`（ARM 控制器端实际工具，已通读）、`xarm_new_product_tool`（现行调用方）及其清理前备份 `D:\python\_backup_xarm_20261202\handlers\joint_flash\`（x86 本地串口参考实现）。完整阅读记录见 `docs/protocol-confirmation.md`；协议映射见 `REUSE_MAP.md` §7-§8。

| 项目 | 核实结果 | 确认级别 |
|---|---|---|
| 烧写执行位置 | **控制器端**。客户端上传 `arm_tool.tar.gz`，解压到 `/home/uf/joint_lite6_flash_tool/`，执行 `sudo python3 flash.py {axis} {board_id} {0\|1} {600} {io_version}`；成功判据为输出含 `ALL_SUCCEED_FLAG:T`（`firmware.py:1079-1109`）。生产 wrapper 只解析该标记，未检查退出码。 | 已在生产工具中运行 |
| 串口切换 / Boot / YMODEM 实现 | 已获取并通读 `tools/arm_tool.tar.gz`；`flash.py` SHA256 `5288ca47ed1bab5a2aaf72f46ca6bd997cb54ae30b6b0b01e4b34d3edacecc36`。细节见 `docs/protocol-confirmation.md`。 | **代码已核实；未实机验证** |
| 软复位帧 | `AA <id> 64 06 07 00 01 <CRC16>`；CRC16 = **Modbus**（poly 0xA001，init 0xFFFF），**低字节先发**，覆盖 `AA id 64 06 07 00 01` 整段。已反算验证 id=1→`11 9A`、id=3→`10 78`、id=9→`10 D2`（`joint_update2.py:11-22`）。新帧 `AA 0D 00 02 <id> <id> 02 07 06 01 00 <CRC>` 同规则，10 条均反算通过。 | 实际 tar 代码 + 反算验证 |
| 引导帧 | `AA <bootID>`；切 921600 后每 **10 ms** 发一次，共 **100 次**（`joint_update2.py:191-197`）；另一处实现为 30 ms × 100（`xarm3_hexcmd.py:164-172`）。 | 实际 tar 代码；时序容差待实机 |
| Boot ID 选择 | 实际代码：1-8 用 `AA <id>`；9 在 `io_version[0] == '1'` 时用 `AA 01`，否则用 `AA 09`；10 用 `AA 0A`；11/12 用 `AA 01`（`joint_update2.py:167`）。1.x = 旧 tgpio，2.x/3.x = 新版末端板（`config.py:77-80`）。 | 代码与版本语义已核实；Boot 进入行为待实机 |
| 末端 `io_version` | `get_tgpio_version()` 正常返回 `(code, "x.y.z")`；读取失败通常返回 `'*.*.*'`，不是空串（`xarm/x3/gpio.py:50-81`）。生产自动选包路径检查 `io_ret != 0`/非空，但烧写调用忽略 `io_ret`（`robot_test_cmd.py:912-919`）。 | 代码已核实；新项目必须校验 `ret == 0` 且版本可解析 |
| YMODEM 变体 | Ymodem-**1K**：数据包 1024 字节 `STX`，头包/结束包 128 字节 `SOH`；头包 `name + \x00 + size + \x20` 补 `\x00`；数据补 `0x1A`；CRC16-**CCITT-0**（poly 0x1021，init 0）**高字节先发**；序号 `seq, 0xff-seq`；`retry=20`；EOT→ACK→空头包→ACK；`abort()` 发两次 CAN（`ymodem.py`）。 | 代码已核实；`timeout=15` 参数未使用，与 MCU 实现需实机核对 |
| 命令字 | `U` 升级、`V` 查版本、`O` 离开 boot（实际未使用）、`M` 重启（`joint_update2.py:49-52`）。 | 实际 tar 代码 |
| 超时 | 发 `U` 后 sleep 1，再 `flushOutput()` / `flushInput()`，最多等 100 次收 `C`；YMODEM 完成后 `read_all` → sleep 0.5 → 发 `M`。**串口未设置 timeout，`YMODEM.send(timeout=15)` 的参数从未使用，`getc()` 可无限阻塞**。生产 wrapper 的 `SSHTransport.exec_command()` 也没有默认超时，`stdout.readlines()` 会无限等待（`ssh.py:180-233`）。 | 代码已核实；两层都需重写安全超时 |
| 波特率 | 业务 2,000,000；Boot 921,600。串口仅设置 `port`/`baudrate`，其余为 pyserial 默认值。 | 代码已核实 |
| BIN 远端文件名 | 关节 `uf_servo_app.bin`、末端 `io_board_app.bin`、安全 `safe_board_app.bin`、电源 `pwr_control_app.bin`、基板 `base_board_app.bin`；板号 8 使用 `ft_app.bin`，但现行生产工具不上传该文件，且 `range(1, 8)` 不会把 8 加入执行列表（`flash.py:96-101`、`firmware.py:1002-1062`）。旧备份 `firmware.py:780-787, 814` 才有 FT 支持。 | 代码已核实；板号 8 不在现行范围 |
| 板号 | 1-8 关节/FT、9 末端、10 安全、11 电源、12 基板（`flash.py:132-172`）。 | 代码已核实 |
| 串口节点（ARM） | 9 → `/dev/ttyAMA2`；10 → `/dev/ttyAMA3`；11 → `/dev/ttyAMA4`；其余（含 1-8、12）→ `/dev/ttyAMA1`（`joint_update2.py:155-168`）。`flash.py` 构造时传入的 `/dev/ttyAMA4` 在单板路径中未使用。 | 代码已核实；实机待确认 |
| 驱动切换命令 | `uname -r` → 检查 `/lib/modules/<ver>/kernel/drivers/tty/serial/amba-pl011_official.ko`；kill `xArmX3-controler` 与 `UserProgramServer`；`rmmod amba-pl011`；`insmod <ko>`；`chmod 0666 /dev/ttyAMA1..4`（`flash.py:104-127`）。命令经 `run_cmd()` 的 `os.popen()` 执行，**只读 stdout、不检查返回码**；`is_root=True` 参数在函数内未使用，实际依赖外层 `sudo python3`。`__main__` 未调用 `sys.exit(succeed)`，进程退出码不反映烧写结果（`flash.py:12-17, 196-215`）。 | 代码已核实；所有命令返回码未检查 |
| `.ko` 部署 | DG1000 实机只读确认：`/lib/modules/5.10.110-rt65-v8-v1.0.2+/kernel/drivers/tty/serial/amba-pl011_official.ko` 存在，44,000 bytes，SHA256 `dad86ba2b8010f505abcbeddf3eef393605ddf45cc6a855db6dc29e3db46b5f4`，`vermagic` 与 `uname -r` 一致。生产 `decompression_flash_tool()` 只执行 `tar -xhvf`，**没有复制 `.ko` 的步骤**（`firmware.py:690-699`），因此生产依赖镜像预置。 | **实机只读确认预置；未加载验证** |
| `.ko` 兼容性 | 归档内 `.ko` 的 `vermagic=5.10.92-rt60-v8-v1.0.1+`、SHA256 `841566a2...`，与 DG1000 的 `5.10.110-rt65-v8-v1.0.2+` 不一致，**不可部署**。`flash.py` 只检查文件存在，不校验 `vermagic`，且不检查 `insmod` 返回码；新项目预检必须校验 `vermagic`。 | 代码 + 实机确认 |
| 失败恢复 | 生产客户端 `firmware.py` 全文没有 `rmmod` / `insmod` / `modprobe` / `pl011` 命令，只上传、解压并调用控制器端 `flash.py`。`flash.py` 的 `finally` 只输出 `ALL_SUCCEED_FLAG`，不恢复 `amba-pl011`、不重启被 kill 的进程；`rmmod`/`insmod` 返回码由 `os.popen()` 丢弃、未检查；生产 wrapper 仅在 `all_succeed` 时 `reboot()`，失败返回 `-10`（`firmware.py:922-926`、`1172-1177`）。 | **阻塞：生产项目也无恢复逻辑，需平台确认人工恢复步骤** |
| 生产 tar 哈希 | 已安装生产工具、生产资源目录与生产 `resources.zip` 内条目均为 28,230 bytes、SHA256 `4ff286cfb0a134a9018bed9cf2917accd4988a3110e29f1e5a9c7d9e74e709dc`，与本仓库样本一致。 | 已核对（2026-12-02）；见 `protocol-confirmation.md §8.3` |
| 参数 3/4 | `is_hardreboot`、`hard_reboot_times` 在单板路径中未被使用；`axis` 也不影响单板烧写（`flash.py:196-215`）。 | 代码已核实；生产 tar 哈希已核对一致，参数行为以此样本为准 |
| `ALL_SUCCEED_FLAG` | 仅当目标 `.ko` 存在、`servo_ids` 非空、每块板 YMODEM 全部 ACK 且无异常时为 T；不证明驱动切换、Flash 写入、重启或版本正确。 | 代码已核实 |
| CRC16 Modbus 实现 | 工作区 `handlers/fittings/common_modules/crc16.py:63 crc_modbus(data)` 可直接复用。 | 已核实 |

**结论**：初版推荐沿用"客户端编排 + 控制器端 `flash.py` 执行"的架构（旧项目已验证），客户端**不自行实现串口协议**；`infrastructure/serial/` 仅作为备选方案保留接口。

## 1. 执行位置

需求描述为：Python 客户端上传烧写工具和 BIN 到控制器，再在控制器端切换串口驱动并执行烧写工具。因此初版应将串口访问和 MCU 烧写进程放在**控制器端**。客户端通过 SSH/SFTP 进行编排和文件传输，不应默认使用 PC 本地串口。

## 2. 预处理

1. 上传烧写工具与目标 BIN。
2. 停止/结束占用目标串口的控制器固件进程。
3. 卸载实时串口驱动：
   - ARM：`amba-pl011`
   - x86：`xr17v35x`
4. 加载标准串口驱动：
   - ARM：`amba-pl011_official`
   - x86：`xr17v35x_official`
5. 检查串口设备节点、权限和波特率配置。
6. 任何一步失败均停止，不进入 Boot 操作。

**DG1000 已确认**（2026-12-02，只读）：目标 `.ko` 由镜像预置，不需要从 `arm_tool.tar.gz` 复制。归档内 `.ko` 面向 `5.10.92-rt60-v8-v1.0.1+`，不能用于实机 `5.10.110-rt65-v8-v1.0.2+`；预检必须校验 `vermagic`，不能只检查文件存在。

驱动切换失败或异常退出时如何恢复实时驱动、是否重启相关服务，必须由控制器平台团队提供经过验证的恢复流程。禁止开发者自行猜测恢复命令。

## 3. 串口映射

| 目标 | 板号 | 串口 | ARM 节点 | x86 节点 |
|---|---:|---:|---|---|
| 关节驱动 | 1-7 | 1 | `/dev/ttyAMA1` | `/dev/ttyXR4` |
| 末端驱动 | 9 | 2 | `/dev/ttyAMA2` | `/dev/ttyXR5` |
| 安全驱动 | 10 | 3 | `/dev/ttyAMA3` | `/dev/ttyXR6` |
| 电源驱动 | 11 | 4 | `/dev/ttyAMA4` | `/dev/ttyXR7` |

业务通信波特率：2,000,000。Boot 通信波特率：921,600。具体串口参数（数据位、校验位、停止位、流控）需从现有工具或协议文档确认。

**已回填（ARM）**：上表与 `flash.py` 的 ARM 映射一致。补充：板号 8（FT）和板号 12（基板）也使用 `/dev/ttyAMA1`，与关节共用；`flash.py:73` 构造时传入的 `/dev/ttyAMA4` 在单板升级路径中未被使用（`joint_update2.py:155-168` 按板号重新选择）。板号 8 虽在 `flash.py` 内有分支，但现行生产工具不上传 `ft_app.bin`，也不把 8 加入执行列表，因此不能据此认为 FT 可用。x86 映射仍来自旧参考实现，未在 DG1000 上验证。

## 4. 需求描述的 Boot 流程

1. 发送软复位私有协议：

   `AA + ID + 64 06 07 00 01 + CRC16`

2. 切换到 921600 波特率。
3. 每隔 10ms 持续发送 Boot 指令：

   `AA + 引导ID`

4. MCU 重启后约 200ms 窗口内进入 Boot。该时序必须实机测量并确定总超时、发送次数和成功判定条件。
5. 发送 ASCII 字符 `U` 请求升级。
6. 等待 MCU 返回 ASCII 字符 `C`。
7. 收到 `C` 后执行 Ymodem 文件传输。
8. 传输成功后发送 ASCII 字符 `M`，请求 MCU 重启。

末端板 Boot ID 兼容规则（实际代码，`joint_update2.py:167`）：板号 9 仅当 `io_version[0] == '1'` 时使用 Boot ID 1，否则使用 9；板号 10 用 `AA 0A`；板号 11/12 用 `AA 01`；板号 1-8 用 `AA <板号>`。`io_version` 来自 `get_tgpio_version()` 的返回字符串。

判定依据已由代码和生产配置确认（`docs/protocol-confirmation.md §5.2`）：`last_tgpio_version='1.2.0'` 为旧版，`last_end_io_version='2.6.0'`、`last_lite6_end_io_version='3.1.0'`、`last_850_end_io_version='3.1.6'` 为新版；即 1.x → Boot ID 1，2.x/3.x → Boot ID 9。**但 Boot 进入行为仍未实机验证**，不能仅根据文件名或版本号声称协议已验证。另有两个代码边界：`'*.*.*'` 会落到 Boot ID 9；首字符判断会把 `10.x` 误判为 1。新项目必须解析 major 并阻断未知值。

## 5. CRC16 和帧格式

**已核实**（见 §0）：软复位帧 CRC16 为 Modbus（0xA001 / 0xFFFF），低字节先发，覆盖 `AA id 64 06 07 00 01` 整段。新帧 `AA 0D 00 02 <id> <id> 02 07 06 01 00 <CRC>` 使用同一 CRC 规则；10 条新帧均已逐条反算通过。旧帧和新帧在 `joint_update2.py:180-183` 中连续发送，中间 `sleep(0.05)`。

**仍需硬件团队确认**：
- `64 06 07 00 01` 各字段含义（旧代码常量名为 `SOFTWARE_RESET=0x0607`，`ctrl_main.py:54`）。
- ID 的长度及编码（现有帧中为 1 字节）。
- 引导帧 `AA <bootID>` 是否需要 CRC、帧间隔和重发规则。
- 末端板 V1.x 与新版的实际 Boot 进入行为（`AA 01` / `AA 09`）；判定依据本身已由代码和生产配置确认（见 §4 与 `docs/protocol-confirmation.md §5.2`），但尚无实机 Boot 成功证据。

在上述参数未确认前，只允许编写协议接口和模拟测试，不允许提交真实硬件烧写实现。

## 6. Ymodem

**已核实**（见 §0）：Ymodem-1K、CRC-CCITT-0 高字节先发、`retry=20`、EOT/空头包收尾序列。

**已发现的实现问题**：`YMODEM.send()` 的 `timeout=15` 参数从未使用，`serial.Serial` 也没有设置 `timeout`，因此 `getc()` 是阻塞读，MCU 无响应时可能永久挂起；非 ACK 响应也不会立即触发重发，而是累计到 20 次后 abort。新项目不得照搬该超时/重试语义。

**仍需确认**：
- MCU 对 NAK / CAN 的处理细节与块序号回绕行为。
- 单包超时、整文件超时的安全上限。
- 传输中断后的 MCU 状态与重新进入 Boot 方法。
- 文件传输完成的可靠判据。

不得把"本地文件发送完成"当成 MCU 已成功接收或写入完成。沿用控制器端 `flash.py` 时，以其 `ALL_SUCCEED_FLAG:T` 为唯一成功判据，并同时检查退出码。

## 7. 重试安全策略（2026-12-02 最终约定）

客户已确认：**初版驱动烧写自动重试为 0，且不存在软复位/硬复位两种重试模式。**

- `flash_retry` 必须为 `0`；配置加载阶段对任何非 `0` 值直接报 `ConfigurationError`，`UpgradeContext` 同样拒绝非 `0` 值。
- 不移植生产 wrapper 的 5 次调用，也不移植“3 次软复位 + 2 次硬复位”语义。本 tar 的 `flash.py` 本就未使用第 3/4 参数，生产 wrapper 的 5 次调用实际是相同调用，不能作为协议依据。生产代码证据见 `REUSE_MAP.md §7.1`（`config.py:180-181`、`firmware.py:1046-1074`）。
- `retry` 配置只用于连接、查询和经确认可安全重试的非破坏性操作，**不得包裹** Boot 进入、Ymodem 传输、Flash 写入或驱动切换。
- Boot 进入失败、Ymodem 失败、写入结果不明或驱动切换失败时：当前设备立即停止并标记 `FAILED`（无法确认 MCU 状态时标记“需人工检查”），不自动重试、不自动恢复驱动/服务、不整机重启，然后按批次规则继续下一台 IP。
- 未获得硬件团队书面确认前，不得通过配置、环境变量或代码分支提高该值。解除限制需要重新评审 Boot 状态识别、重复写入安全性和失败恢复流程，并补充回归测试。

## 8. 关节轴

- 逐轴识别、逐轴烧写。
- 同一时间只允许一个关节轴进入烧写流程。
- 每轴记录轴号、版本、Boot 进入结果、Ymodem 结果、重启确认及耗时。
- 任一轴失败立即停止该设备剩余模块，不继续烧写其它板。
- **烧写前必须断使能**：2026-12-04 真机确认，机械臂仍处于使能状态时烧写
  会返回 `ALL_SUCCEED_FLAG:F`。`ControllerFlashTool` 在上传任何文件前读取
  SDK rich 上报的 `motor_enable_states`（0=断使能，1=使能）；任一轴使能、
  为 `-1`（上报未到）或读取失败都拒绝烧写（`DEVICE_NOT_DISABLED` /
  `DEVICE_READ_FAILED`），不上传、不切换驱动。该门禁**只在 Servo 模块
  （板号 1-7）生效**；末端（9）、安全（10）、电源（11）板不要求断使能。
- **断使能必须是“可读”状态**：请在控制器/Studio 中断使能（motion enable
  off），保持控制器处于正常状态；**不要按急停**。真机确认急停状态
  `get_state` 返回 state 4，`get_servo_version` 返回 code 10，预检无法读取
  版本，`motor_enable_states` 也不可用。生产工具推荐急停是因为它在断使能
  **之前**已经读完版本；本工具在预检阶段会重新读版本，因此需要可读的断使能
  状态。
- 模块为 `READY` 时按 `1..axis_count` 烧写全部轴，不做同版本跳过；全部轴
  达标时由预检判为 `SKIPPED`。

## 9. 控制器整机恢复与重启

- 驱动模块全部成功后，通过一次整机重启恢复标准串口驱动和控制器服务；这是生产工具既有的唯一恢复手段。
- 本 tar 的 `flash.py` **没有**恢复 `amba-pl011`、没有重新启动被 kill 的 `xArmX3-controler` / `UserProgramServer`；失败时控制器会停留在驱动已切换、服务已停止的状态。成功路径的 `send_reset_for_safe_and_pwr()`（`flash.py:179-183`）只复位 10/11 号板，不是控制器驱动/服务恢复；生产客户端也没有启动这两个进程的命令（仅 x86 init 模板 `firmware.py:56` 例外）。生产工具同样没有失败恢复逻辑：`firmware.py:922-926` 仅在 `all_succeed` 时调用 `reboot()`，失败返回 `-10`；且 `reboot()` 无论实际结果都置 `reboot_result=True`（`firmware.py:433-435`）。恢复命令必须由平台/硬件团队提供，禁止猜。
- DG1000 实机检查时加载的是标准 `amba_pl011`，不是 `amba_pl011_official`；本次未执行 `rmmod`/`insmod`，因此“文件存在且 `vermagic` 匹配”仍不等于“官方模块已成功加载”。
- 仅在所有启用模块完成且无失败、无取消时，执行一次控制器整机重启。
- 驱动板发送 `M` 的 MCU 重启不计入控制器整机重启。
- 任一失败或中断时不自动重启控制器；现场恢复只能由人工执行平台确认的步骤，或整机重启。

### 9.1 初版行为基线：按生产工具逻辑（2026-12-02 决定）

需求方决定初版按 `xarm_new_product_tool` 的既有逻辑执行，不增加生产工具没有的独立验证或自动恢复步骤：

- 客户端不部署 `.ko`、不执行 `rmmod` / `insmod`；依赖 DG1000 镜像预置，由控制器端 `flash.py` 在烧写流程内联完成驱动切换。
- 初版不设置“单独加载 `.ko` 并恢复”的维护窗口验证门禁；该验证和平台恢复流程继续作为已知风险记录在 `TASKS.md`，不阻塞初版开发。
- 执行契约与生产一致：上传 `arm_tool.tar.gz` → 解压到 `/home/uf/joint_lite6_flash_tool` → 上传 BIN → `sudo python3 flash.py {axis} {s_id} {0} {600} {io_version}` → 解析 `ALL_SUCCEED_FLAG:T`。
- 失败处理与生产一致：停止当前设备，不恢复驱动/服务、不自动重启、不重试；标记 `FAILED`（无法确认 MCU 状态时标记“需人工检查”），继续下一台 IP。
- 成功处理与生产一致：所有启用模块完成后整机重启一次，重连后复检版本。

仍保留的新项目安全约束（不属于“生产逻辑”，不得因本决定删除）：

- `flash_retry = 0`，每块板只调用一次 `flash.py`；不移植生产 wrapper 的 5 次调用或 3 软 + 2 硬重试。
- 除 `ALL_SUCCEED_FLAG:T` 外同时检查进程退出码，并在重启后复检版本；不把标志单独当作写入成功或版本正确的证据。
- 不猜测任何恢复命令；平台给出书面恢复流程前，失败现场只能人工处理或整机重启。

### 9.2 H23 恢复流程（2026-12-04 项目负责人确认）

项目负责人 2026-12-04 确认的失败处理流程：

1. 任一关节烧写失败后**立即停止当前设备，不继续烧剩余关节**；不重试、
   不自动重启。
2. 由操作员**手动重启控制器**。控制器启动会自动恢复关节驱动与服务。
3. 若手动重启后仍无法恢复（例如关节 Bootloader 挂死、关节通信不上），
   由操作员执行**硬重启**。
4. 最后汇总失败的板卡/关节，作为现场处理记录；不把失败当作成功。

工具侧约束：

- 工具不自动发送串口复位命令，也不自动重启控制器；失败路径只记录并停止
  （AGENTS.md 规则 7、9）。
- `flash.py` 的 `finally` 只输出 `ALL_SUCCEED_FLAG`，不恢复驱动/服务
  （`flash.py:191-193`）；因此“手动重启控制器”是恢复正常状态的既定手段。
- 控制器端已核实的复位原语（`joint_update2.py`）仅作协议参考，不作为工具的
  自动恢复动作：
  - `RESTART_CMD = b'M'`（921,600，Ymodem 完成后/超时）；
  - `SOFTWARE_RESET_CMD_LIST` / `software_reset_cmd_new`（2,000,000，进入
    Boot 前的软复位帧）。
- 失败现场不要继续烧写其他关节；不要删除日志与 `ALL_SUCCEED_FLAG` 输出。
