# DRIVER_FLASH.md — 驱动板烧写流程与协议约束

> 本文描述驱动板烧写的执行位置、协议参数、驱动切换、重试与恢复约束。
> CRC16 参数、帧字段含义、Boot 时序容差、Ymodem 变体及恢复策略必须以
> 硬件团队确认的协议资料或实际设备行为为准；未经确认的字段不得猜测实现。

## 0. 协议事实与调用契约

### 0.1 执行位置与调用

- 烧写工具为控制器端 `flash.py`，位于 `tools/arm_tool.tar.gz`。归档内
  `flash.py` 的 SHA256 为
  `5288ca47ed1bab5a2aaf72f46ca6bd997cb54ae30b6b0b01e4b34d3edacecc36`；
  归档样本 28,230 bytes，SHA256 为
  `4ff286cfb0a134a9018bed9cf2917accd4988a3110e29f1e5a9c7d9e74e709dc`。
- 客户端上传归档为 `/home/uf/tmp-joint-flash-tool`，再解压到
  `/home/uf/joint_lite6_flash_tool/`。
- 每块板按 `common.retry` 执行 `flash.py`，单次命令为：
  `sudo python3 /home/uf/joint_lite6_flash_tool/flash.py {axis} {board_id} {0|1} {600} {io_version}`。
  单板路径不使用第 1、3、4 个参数；单次烧写不受 `axis` 影响。失败后按
  §7 重新执行整条命令。
- `flash.py` 的 `__main__` 没有 `sys.exit(succeed)`，烧写失败时进程退出码
  仍可能为 `0`。退出码只能发现解释器崩溃（语法错误、导入失败、未捕获
  异常导致的非零退出），不能证明烧写成功。
- 成功判据为输出含 `ALL_SUCCEED_FLAG:T` **且**进程退出码为 `0`，并且
  没有 `SINGLE_SUCCEED_FLAG:F`。`ALL_SUCCEED_FLAG:T` 仅当目标 `.ko` 存在、
  `servo_ids` 非空、每块板 YMODEM 全部 ACK 且无异常时为 T；它只表示
  YMODEM 完成，不证明驱动切换、Flash 写入、重启或版本正确性。版本正确性
  必须在整机重启后复检。
- 客户端**不自行实现串口协议**，只负责上传、解压、调用控制器端 `flash.py`
  并解析输出；`infrastructure/serial/` 仅作为备选方案保留接口。

### 0.2 帧、Boot 与 YMODEM

- 软复位帧：`AA <id> 64 06 07 00 01 <CRC16>`。CRC16 为 **Modbus**
  （poly `0xA001`，init `0xFFFF`），**低字节先发**，覆盖
  `AA id 64 06 07 00 01` 整段。新帧
  `AA 0D 00 02 <id> <id> 02 07 06 01 00 <CRC>` 使用同一 CRC 规则。
- 引导帧：`AA <bootID>`；切 921600 后每 **10 ms** 发一次，共 **100 次**，
  另一处实现为 30 ms × 100。时序容差须按硬件团队确认值执行。
- Boot ID 选择：1-8 用 `AA <id>`；9 在末端版本 major 为 1 时用 `AA 01`，
  major 为 2/3 时用 `AA 09`；10 用 `AA 0A`；11/12 用 `AA 01`。
  1.x 为旧 tgpio，2.x/3.x 为新版末端板。实现必须解析 major：
  1 → 1、2/3 → 9，其余值阻断；不能只看首字符（`10.x` 会误判为 1，
  `*.*.*` 会误判为 9）。
- 末端 `io_version`：`get_tgpio_version()` 正常返回 `(code, "x.y.z")`；
  读取失败通常返回 `'*.*.*'`，不是空串。必须校验 `ret == 0` 且版本可解析，
  不能用 `*.*.*` 猜 Boot ID。
- YMODEM 变体：Ymodem-**1K**，数据包 1024 字节 `STX`，头包/结束包 128 字节
  `SOH`；头包 `name + \x00 + size + \x20` 补 `\x00`；数据补 `0x1A`；
  CRC16-**CCITT-0**（poly `0x1021`，init `0`）**高字节先发**；序号
  `seq, 0xff-seq`；`retry=20`；EOT→ACK→空头包→ACK；`abort()` 发两次 CAN。
- 命令字：`U` 升级、`V` 查版本、`O` 离开 boot（未使用）、`M` 重启。
- 超时：`YMODEM.send(timeout=15)` 的参数未使用，串口也未设置 timeout，
  `getc()` 可无限阻塞；客户端 SSH 命令同样必须设置超时，不能无限等待。
- 波特率：业务 2,000,000；Boot 921,600。

### 0.3 板卡、串口与驱动切换

- BIN 远端文件名：关节 `uf_servo_app.bin`、末端 `io_board_app.bin`、
  安全 `safe_board_app.bin`、电源 `pwr_control_app.bin`、基板
  `base_board_app.bin`。板号 8（FT）虽在 `flash.py` 内有 `ft_app.bin`
  分支，但现行流程不上传该文件，也不把板号 8 加入执行列表，**不在支持
  范围**。
- 板号：1-8 关节/FT、9 末端、10 安全、11 电源、12 基板。
- 串口节点（ARM）：9 → `/dev/ttyAMA2`；10 → `/dev/ttyAMA3`；
  11 → `/dev/ttyAMA4`；其余（含 1-8、12）→ `/dev/ttyAMA1`。
  构造时传入的 `/dev/ttyAMA4` 在单板路径中未使用。
- `x86_64` DG1000 使用 `tools/x86_tool.tar.gz`，上传为
  `/home/uf/tmp-joint-flash-tool`，解压到 `/home/uf/joint_1300_flash_tool/`；
  串口节点由 x86 工具内部选择：`/dev/ttyXR0`（关节等）、`/dev/ttyXR1`
  （9 号板）、`/dev/ttyXR2`（10 号板）、`/dev/ttyXR3`（11 号板），驱动为
  `drivers/xr17v35x_official.ko`。命令按旧生产工具为
  `python3 /home/uf/joint_1300_flash_tool/flash.py {axis} {s_id} {0|1} 600 1`
  （外层不加 `sudo`，工具内部自行调用 `sudo`；失败后按 `common.retry`
  重新执行，前 3 次第 3 参为 `0`、第 4 次起为 `1`）；9 号板不要求传入
  `io_version`。
- 驱动切换命令：`uname -r` → 检查
  `/lib/modules/<ver>/kernel/drivers/tty/serial/amba-pl011_official.ko`；
  kill `xArmX3-controler` 与 `UserProgramServer`；`rmmod amba-pl011`；
  `insmod <ko>`；`chmod 0666 /dev/ttyAMA1..4`。这些命令经 `os.popen()`
  执行，只读 stdout、不检查返回码；`is_root` 参数未使用，实际依赖外层
  `sudo python3`。
- `.ko` 部署：DG1000 镜像预置
  `/lib/modules/5.10.110-rt65-v8-v1.0.2+/kernel/drivers/tty/serial/amba-pl011_official.ko`
  （44,000 bytes，SHA256
  `dad86ba2b8010f505abcbeddf3eef393605ddf45cc6a855db6dc29e3db46b5f4`，
  `vermagic` 与 `uname -r` 一致），不需要从归档复制。归档内 `.ko` 的
  `vermagic=5.10.92-rt60-v8-v1.0.1+`、SHA256 `841566a2...`，与 DG1000
  内核不一致，**不可部署**。`flash.py` 只检查文件存在，不校验 `vermagic`，
  也不检查 `insmod` 返回码；预检必须校验 `vermagic`。
- 失败恢复：`flash.py` 的 `finally` 只输出 `ALL_SUCCEED_FLAG`，不恢复
  `amba-pl011`、不重启被 kill 的进程；`rmmod`/`insmod` 返回码被丢弃。
  客户端不部署 `.ko`、不执行 `rmmod`/`insmod`；单板失败后按 `common.retry`
  重新执行 `flash.py`，重试耗尽仍失败则停止当前设备，不自动恢复、不自动
  重启。

## 1. 执行位置

Python 客户端上传烧写工具和 BIN 到控制器，再在控制器端切换串口驱动并
执行烧写工具。串口访问和 MCU 烧写进程放在**控制器端**。客户端通过
SSH/SFTP 进行编排和文件传输，不默认使用 PC 本地串口。

## 2. 预处理

1. 上传烧写工具与目标 BIN。
2. 停止/结束占用目标串口的控制器固件进程。
3. 卸载实时串口驱动：
   - ARM：`amba-pl011`
4. 加载标准串口驱动：
   - ARM：`amba-pl011_official`
5. 检查串口设备节点、权限和波特率配置。
6. 任何一步失败均停止，不进入 Boot 操作。

DG1000 目标 `.ko` 由镜像预置，不需要从 `arm_tool.tar.gz` 复制。归档内
`.ko` 面向 `5.10.92-rt60-v8-v1.0.1+`，不能用于 `5.10.110-rt65-v8-v1.0.2+`；
预检必须校验 `vermagic`，不能只检查文件存在。

驱动切换失败或异常退出时如何恢复实时驱动、是否重启相关服务，必须由
控制器平台团队提供经过验证的恢复流程。禁止开发者自行猜测恢复命令。

## 3. 串口映射

| 目标 | 板号 | 串口 | ARM 节点 |
|---|---:|---:|---|
| 关节驱动 | 1-7 | 1 | `/dev/ttyAMA1` |
| 末端驱动 | 9 | 2 | `/dev/ttyAMA2` |
| 安全驱动 | 10 | 3 | `/dev/ttyAMA3` |
| 电源驱动 | 11 | 4 | `/dev/ttyAMA4` |

业务通信波特率：2,000,000。Boot 通信波特率：921,600。具体串口参数
（数据位、校验位、停止位、流控）需从现有工具或协议文档确认。

补充：板号 8（FT）和板号 12（基板）也使用 `/dev/ttyAMA1`，与关节共用；
`flash.py` 构造时传入的 `/dev/ttyAMA4` 在单板升级路径中未被使用
（按板号重新选择）。板号 8 虽在 `flash.py` 内有分支，但现行流程不上传
`ft_app.bin`，也不把 8 加入执行列表，因此不能据此认为 FT 可用。

## 4. Boot 流程

1. 发送软复位私有协议：

   `AA + ID + 64 06 07 00 01 + CRC16`

2. 切换到 921600 波特率。
3. 每隔 10 ms 持续发送 Boot 指令：

   `AA + 引导ID`

4. MCU 重启后约 200 ms 窗口内进入 Boot。该时序必须按硬件团队确认值
   确定总超时、发送次数和成功判定条件。
5. 发送 ASCII 字符 `U` 请求升级。
6. 等待 MCU 返回 ASCII 字符 `C`。
7. 收到 `C` 后执行 Ymodem 文件传输。
8. 传输成功后发送 ASCII 字符 `M`，请求 MCU 重启。

末端板 Boot ID 兼容规则：板号 9 按末端版本 major 选择（1.x → Boot ID 1，
2.x/3.x → Boot ID 9）；板号 10 用 `AA 0A`；板号 11/12 用 `AA 01`；
板号 1-8 用 `AA <板号>`。`io_version` 来自 `get_tgpio_version()` 的
返回字符串。Boot 进入行为必须经过硬件确认，不能仅根据文件名或版本号
声称协议已验证。客户端必须解析 major 并阻断未知值。

## 5. CRC16 和帧格式

软复位帧 CRC16 为 Modbus（`0xA001` / `0xFFFF`），低字节先发，覆盖
`AA id 64 06 07 00 01` 整段。新帧
`AA 0D 00 02 <id> <id> 02 07 06 01 00 <CRC>` 使用同一 CRC 规则；旧帧和
新帧连续发送，中间 `sleep(0.05)`。

**仍需硬件团队确认**：

- `64 06 07 00 01` 各字段含义。
- ID 的长度及编码（现有帧中为 1 字节）。
- 引导帧 `AA <bootID>` 是否需要 CRC、帧间隔和重发规则。
- 末端板 V1.x 与新版的实际 Boot 进入行为（`AA 01` / `AA 09`）。

在上述参数未确认前，只允许编写协议接口和模拟测试，不允许提交真实硬件
烧写实现。

## 6. Ymodem

Ymodem-1K、CRC-CCITT-0 高字节先发、`retry=20`、EOT/空头包收尾序列。

**已知实现问题**：`YMODEM.send()` 的 `timeout=15` 参数从未使用，
`serial.Serial` 也没有设置 `timeout`，因此 `getc()` 是阻塞读，MCU 无响应
时可能永久挂起；非 ACK 响应也不会立即触发重发，而是累计到 20 次后 abort。
客户端不得照搬该超时/重试语义。

**仍需确认**：

- MCU 对 NAK / CAN 的处理细节与块序号回绕行为。
- 单包超时、整文件超时的安全上限。
- 传输中断后的 MCU 状态与重新进入 Boot 方法。
- 文件传输完成的可靠判据。

不得把“本地文件发送完成”当成 MCU 已成功接收或写入完成。沿用控制器端
`flash.py` 时，以其 `ALL_SUCCEED_FLAG:T` 为成功判据，并同时检查退出码。

## 7. 重试安全策略

**驱动烧写失败后按 `common.retry` 重新执行控制器端 `flash.py`。**

与旧生产工具一致：重试不是客户端在串口上直接发送字符 `M`，而是重新执行
完整 `flash.py` 流程（kill 进程、切换串口驱动、进入 Boot、Ymodem 传输、
发送 `M` 重启 MCU）。

- `retry = N`：首次失败后最多再试 `N` 次，总尝试次数为 `N + 1`；
  `retry = 0` 不重试。配置校验范围为 `0..4`，其中 `retry = 4` 对应旧
  生产工具最多 3 次软重启 + 2 次硬重启、共 5 次尝试。
- 沿用旧生产工具参数策略：前 3 次尝试第 3 个参数传 `0`（软重启），
  第 4 次起传 `1`（硬重启）；第 4 个参数固定 `600`。
- 任一板某次尝试成功（`ALL_SUCCEED_FLAG:T` 且退出码 0）后立即停止该板
  重试，进入下一块板；重试耗尽仍失败则停止当前设备后续板卡/模块，标记
  `FAILED`（无法确认 MCU 状态时标记“需人工检查”），不自动恢复驱动/服务、
  不整机重启，然后按批次规则继续下一台 IP。
- 每次尝试记录 `board <id> attempt <n>/<total> (reboot_mode=soft|hard)`；
  失败后重试记 WARNING；最终结果、安装报告步骤和日志包含 `attempts=<n>`。
- 驱动烧写重试统一由 `common.retry` 控制。

## 8. 关节轴

- 逐轴识别、逐轴烧写。
- 同一时间只允许一个关节轴进入烧写流程。
- 每轴记录轴号、版本、Boot 进入结果、Ymodem 结果、重启确认及耗时。
- 任一轴失败立即停止该设备剩余模块，不继续烧写其它板。
- **烧写前必须断使能**：机械臂仍处于使能状态时烧写会返回
  `ALL_SUCCEED_FLAG:F`。`ControllerFlashTool` 在上传任何文件前读取 SDK
  rich 上报的 `motor_enable_states`（0=断使能，1=使能）；任一轴使能、
  为 `-1`（上报未到）或读取失败都拒绝烧写（`DEVICE_NOT_DISABLED` /
  `DEVICE_READ_FAILED`），不上传、不切换驱动。该门禁**只在 Servo 模块
  （板号 1-7）生效**；末端（9）、安全（10）、电源（11）板不要求断使能。
- **断使能必须是“可读”状态**：请在控制器/Studio 中断使能（motion enable
  off），保持控制器处于正常状态；**不要按急停**。急停状态下 `get_state`
  返回 state 4，`get_servo_version` 返回 code 10，预检无法读取版本，
  `motor_enable_states` 也不可用。本工具在预检阶段会重新读版本，因此需要
  可读的断使能状态。
- 模块为 `READY` 时按 `1..axis_count` 烧写全部轴，不做同版本跳过；全部轴
  达标时由预检判为 `SKIPPED`。

## 9. 控制器整机恢复与重启

- 驱动模块全部成功后，通过一次整机重启恢复标准串口驱动和控制器服务。
- `flash.py` **没有**恢复 `amba-pl011`、没有重新启动被 kill 的
  `xArmX3-controler` / `UserProgramServer`；失败时控制器会停留在驱动已
  切换、服务已停止的状态。成功路径的 `send_reset_for_safe_and_pwr()` 只
  复位 10/11 号板，不是控制器驱动/服务恢复；客户端也没有启动这两个进程的
  命令。恢复命令必须由平台/硬件团队提供，禁止猜。
- DG1000 上标准模块为 `amba_pl011`，不是 `amba_pl011_official`；未执行
  `rmmod`/`insmod` 时，因此“文件存在且 `vermagic` 匹配”仍不等于“官方
  模块已成功加载”。
- 仅在所有启用模块完成且无失败、无取消时，执行一次控制器整机重启。
- 驱动板发送 `M` 的 MCU 重启不计入控制器整机重启。
- 任一失败或中断时不自动重启控制器；现场恢复只能由人工执行平台确认的
  步骤，或整机重启。

### 9.1 行为基线

- 客户端不部署 `.ko`、不执行 `rmmod` / `insmod`；依赖 DG1000 镜像预置，
  由控制器端 `flash.py` 在烧写流程内联完成驱动切换。
- 不设置“单独加载 `.ko` 并恢复”的维护窗口验证门禁；相关平台恢复流程
  仍作为已知风险保留，不阻塞当前版本。
- 执行契约（aarch64）：上传 `arm_tool.tar.gz` → 解压到
  `/home/uf/joint_lite6_flash_tool` → 上传 BIN →
  `sudo python3 flash.py {axis} {s_id} {0|1} {600} {io_version}` →
  解析 `ALL_SUCCEED_FLAG:T`。
- 执行契约（x86_64）：上传 `x86_tool.tar.gz` → 解压到
  `/home/uf/joint_1300_flash_tool` → 上传 BIN →
  `python3 flash.py {axis} {s_id} {0|1} {600} 1` → 解析
  `ALL_SUCCEED_FLAG:T`。
- 上述命令在单板失败后按 `common.retry` 重新执行；前 3 次尝试第 3 参为
  `0`（软重启），第 4 次起为 `1`（硬重启）。
- 失败处理：按 `common.retry` 重新执行 `flash.py`；重试耗尽后停止当前
  设备，不恢复驱动/服务、不自动重启；标记 `FAILED`（无法确认 MCU 状态时
  标记“需人工检查”），继续下一台 IP。
- 成功处理：所有启用模块完成后整机重启一次，重连后复检版本。

安全约束：

- 单板失败后按 `common.retry` 重新执行 `flash.py`：`retry = N` 总尝试
  次数为 `N + 1`，前 3 次软重启参数、第 4 次起硬重启参数；重试是重新
  执行整个 `flash.py`，不自行发送字符 `M`。
- 除 `ALL_SUCCEED_FLAG:T` 外同时检查进程退出码，并在重启后复检版本；
  不把标志单独当作写入成功或版本正确的证据。
- 不猜测任何恢复命令；平台给出书面恢复流程前，失败现场只能人工处理或
  整机重启。

### 9.2 失败后的现场恢复流程

1. 任一关节烧写失败且重试耗尽后**立即停止当前设备，不继续烧剩余关节**；
   不自动重启。
2. 由操作员**手动重启控制器**。控制器启动会自动恢复关节驱动与服务。
3. 若手动重启后仍无法恢复（例如关节 Bootloader 挂死、关节通信不上），
   由操作员执行**硬重启**。
4. 最后汇总失败的板卡/关节，作为现场处理记录；不把失败当作成功。

工具侧约束：

- 客户端不自行发送串口复位命令或字符 `M`，也不自动重启控制器；单板失败
  后通过按 `common.retry` 重新执行控制器端 `flash.py` 完成重试，重试耗尽
  后只记录并停止。
- `flash.py` 的 `finally` 只输出 `ALL_SUCCEED_FLAG`，不恢复驱动/服务；
  因此“手动重启控制器”是恢复正常状态的既定手段。
- 控制器端复位原语仅作协议参考，不作为工具的自动恢复动作：
  - `RESTART_CMD = b'M'`（921,600，Ymodem 完成后/超时）；
  - `SOFTWARE_RESET_CMD_LIST` / `software_reset_cmd_new`（2,000,000，进入
    Boot 前的软复位帧）。
- 失败现场不要继续烧写其他关节；不要删除日志与 `ALL_SUCCEED_FLAG` 输出。
