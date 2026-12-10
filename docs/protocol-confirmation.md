# Phase 0 资料确认记录

> 状态：**第一项已完成；生产项目复核已完成；DG1000 `.ko` 预置已实机只读确认（存在且 `vermagic` 匹配，未加载验证）**。
> 本文只记录从 `tools/arm_tool.tar.gz`、`xarm_new_product_tool` 调用方代码及 DG1000 实机只读命令中直接读到的事实；凡是仍需实机确认的内容，均单独标为“待实机”。

## 1. 来源与完整性

| 项目 | 值 |
|---|---|
| 来源 | `tools/arm_tool.tar.gz`（28,230 bytes，SHA256 `4ff286cfb0a134a9018bed9cf2917accd4988a3110e29f1e5a9c7d9e74e709dc`） |
| 解压方式 | 解压到独立临时目录，仅读取源码；未执行 `flash.py`，未运行任何 `sudo`、`rmmod`、`insmod`、串口或 YMODEM 代码 |
| 关键文件 SHA256 | `flash.py` `5288ca47ed1bab5a2aaf72f46ca6bd997cb54ae30b6b0b01e4b34d3edacecc36` |
| | `joint_flash/joint_update2.py` `78f9e01a650b60ede3713960c0f9f5f32997e2112c5dcf85c82e8eb3a46394d2` |
| | `joint_flash/ymodem.py` `7df3e16d1f1755a595fb72c659d12cc92367b86be9b4b080ebb8641d735cb456` |
| | `drivers/amba-pl011_official.ko` `841566a2a26acca1097e8c013aba281e23680cb953e789ab621f62c1866bd560` |
| 归档 `.ko` 目标内核 | `vermagic=5.10.92-rt60-v8-v1.0.1+`（与 DG1000 实机 `5.10.110-rt65-v8-v1.0.2+` 不一致） |

归档包含：

```
joint_lite6_flash_tool/flash.py
joint_lite6_flash_tool/drivers/amba-pl011_official.ko
joint_lite6_flash_tool/joint_flash/joint_update2.py
joint_lite6_flash_tool/joint_flash/ymodem.py
joint_lite6_flash_tool/joint_flash/__pycache__/*.cpython-38.pyc
```

`__pycache__` 中 `.pyc` 的 source size / mtime 与同目录 `.py` 完全一致（CPython 3.8 时间戳模式），未发现源码与字节码不一致；本次结论以 `.py` 源码为准。

## 2. 烧写调用契约

生产工具 `xarm_new_product_tool/handlers/tools/firmware.py:1078-1082` 对每块板单独调用：

```bash
sudo python3 /home/uf/joint_lite6_flash_tool/flash.py {axis} {board_id} {0|1} {600} {io_version}
```

`flash.py:196-215` 的参数解析：

| 参数 | 含义 | 本 tar 版本中的实际使用情况 |
|---|---|---|
| 1 `axis` | 机械臂轴数 | 只传给 `JointUpdate(robot_type=axis)`；单板路径 `start_upgrade_single` 不使用 `robot_type`。**对本工具实际烧写无影响** |
| 2 `servo_ids` | 逗号分隔的板号 | 逐板循环烧写；生产工具每次只传一个板号 |
| 3 `is_hardreboot` | 注释称软/硬复位选择 | **未使用** |
| 4 `hard_reboot_times` | 注释称硬复位等待次数 | **未使用** |
| 5 `io_version` | 末端板版本字符串 | 仅在 `upgrade_id == 9` 时用于选择 Boot ID；`io_version[0]` 为空或 `None` 会抛异常。SDK 的 `get_tgpio_version()` 正常返回 `(code, "x.y.z")`，读取失败时通常返回 `'*.*.*'` 而不是空串 |

结论：`flash.py` 自身**没有软/硬复位重试逻辑**；生产工具的“3 软 + 2 硬”共 5 次调用完全在 `firmware.py:1046-1074` 的循环中，传入的第 3 个参数在本版本 `flash.py` 中不起作用。若现场使用的 tar 与本文件哈希不同，需重新核对。

## 3. 串口节点（ARM）

`joint_update2.py:155-168` 的 `_upload_firmware()` 按板号选择节点；`flash.py:73` 构造 `JointUpdate(port='/dev/ttyAMA4')` 时传入的 `port` 在单板路径中**未被使用**（`start_upgrade_single` 未把 `self.port` 传给 `_upload_firmware`）。

| 板号 | 用途 | 串口节点 | 固件文件名 | 复位帧 ID | Boot ID |
|---:|---|---|---|---|---|
| 1-7 | 关节驱动 | `/dev/ttyAMA1` | `uf_servo_app.bin` | 同板号 | `AA <板号>` |
| 8 | FT 传感器 | `/dev/ttyAMA1` | `ft_app.bin` | 8 | `AA 08` |
| 9 | 末端驱动 | `/dev/ttyAMA2` | `io_board_app.bin` | 9 | `io_version[0] == '1'` → `AA 01`，否则 `AA 09` |
| 10 | 安全驱动 | `/dev/ttyAMA3` | `safe_board_app.bin` | 10 | `AA 0A` |
| 11 | 电源驱动 | `/dev/ttyAMA4` | `pwr_control_app.bin` | **1** | `AA 01` |
| 12 | 基板 | `/dev/ttyAMA1` | `base_board_app.bin` | **1** | `AA 01` |

注意：

- 电源板 11 和基板 12 的复位帧/Boot ID 都按 **ID 1** 发送，日志中也把 11 映射为 1（`flash.py:81-83`、`flash.py:173`）。
- 现行生产工具只上传 `uf_servo_app.bin`、`io_board_app.bin`、`safe_board_app.bin`、`pwr_control_app.bin`、`base_board_app.bin`，**不上传 `ft_app.bin`**，且 `intersection` 只取 1-7，板号 8 不会进入执行列表（`firmware.py:1002-1037`）。因此板号 8 的烧写路径在当前生产工具中缺少所需文件，不能视为可用。旧备份 `handlers/tools/firmware.py:780-787, 814` 曾支持 `ft_bin_file`/板号 8，但该能力未进入当前生产版本。
- 板号 12 与关节板共用 `/dev/ttyAMA1`；串行执行时不会同时占用，但这是实际映射，不是 `/dev/ttyAMA4`。
- 板号没有范围校验：除 8/9/10/11/12 外的任意整数都会走关节分支（`/dev/ttyAMA1` + `uf_servo_app.bin`）。调用方必须自己限制板号集合。

## 4. `amba-pl011` 驱动切换命令

`flash.py:85-127` 的 `_flash()` 按以下顺序执行：

```bash
uname -r
# 拼出：/lib/modules/$(uname -r)/kernel/drivers/tty/serial/amba-pl011_official.ko
# 若该路径不存在：记录错误并返回 False，不进入后续步骤
kill -9 `ps aux | grep 'xArmX3-controler' | sort -nrk 3,3 | head -n 1 | awk '{print $2}'`
kill -9 `ps -aux | grep UserProgramServer | head -n 1 | awk '{print $2}'`
# sleep 1
rmmod amba-pl011
# sleep 0.5
insmod /lib/modules/$(uname -r)/kernel/drivers/tty/serial/amba-pl011_official.ko
# sleep 0.5
chmod 0666 /dev/ttyAMA1
chmod 0666 /dev/ttyAMA2
chmod 0666 /dev/ttyAMA3
chmod 0666 /dev/ttyAMA4
# sleep 1
```

已核实的限制：

1. `run_cmd()` 使用 `os.popen()`，只读取输出，**不检查返回码**（`flash.py:12-17`）。`rmmod`、`insmod`、`chmod` 失败时不会中止，也不会使 `ALL_SUCCEED_FLAG` 变为 F；只有最开始的目标 `.ko` 是否存在会被检查。
2. 归档内只有 `drivers/amba-pl011_official.ko`，而 `flash.py` 只读取 `/lib/modules/$(uname -r)/kernel/drivers/tty/serial/amba-pl011_official.ko`。**归档内没有任何把该文件复制到目标路径的步骤**。需向平台/生产确认该路径是否在 DG1000 镜像中预置。
3. 烧写结束后**没有恢复** `amba-pl011` 实时驱动、没有重新启动被 kill 的固件进程；失败时控制器会停留在“固件进程已杀、官方串口驱动已载入”的状态。成功路径的 `send_reset_for_safe_and_pwr()`（`flash.py:179-183`）只向安全板/电源板发送复位帧，不是控制器驱动或服务恢复；客户端全项目也没有启动 `xArmX3-controler` / `UserProgramServer` 的命令（仅 x86 init 模板 `firmware.py:56` 用 screen 启动）。恢复流程仍未确认。
4. `kill` 命令使用反引号替换，目标进程不存在时替换为空，`kill -9` 会报错但被忽略；`grep` 模式 `xArmX3-controler` 为源码原样（拼写如此）。

## 5. 复位帧与 Boot ID 规则

### 5.1 软复位帧

旧帧（`joint_update2.py:11-22`）：

```
AA <id> 64 06 07 00 01 <CRC_lo> <CRC_hi>
```

新帧（`joint_update2.py:23-34`）：

```
AA 0D 00 02 <id> <id> 02 07 06 01 00 <CRC_lo> <CRC_hi>
```

发送顺序（`joint_update2.py:180-183`）：先发旧帧，`sleep(0.05)`，再发新帧。

CRC 参数已用工作区 `crc_modbus()` 逐帧反算确认：**CRC16-Modbus（poly 0xA001，init 0xFFFF），低字节先发，覆盖 CRC 之前的整段帧**。旧帧与新帧均成立。

实际选择的帧 ID：

| 板号 | 旧帧索引 | 实际帧 ID | 新帧索引 | 实际帧 ID |
|---:|---:|---:|---:|---:|
| 1-8 | `id - 1` | 同板号 | `id - 1` | 同板号 |
| 9 | 8 | 9 | 8 | 9 |
| 10 | 9 | 10 | 9 | 10 |
| 11 | 0 | **1** | 0 | **1** |
| 12 | 0 | **1** | 0 | **1** |

旧帧 id=1/3/9 的 CRC 与现有文档一致（`11 9A` / `10 78` / `10 D2`）；新帧 10 条全部反算通过。

### 5.2 Boot ID 选择

`joint_update2.py:167` 的实际表达式：

```python
boot_cmd = BOOTLOADER_CMD_LIST[0] if (upgrade_id == 9 and io_version[0] == '1') or upgrade_id > 10 \
           else BOOTLOADER_CMD_LIST[upgrade_id - 1]
```

由此得到：

| 板号 | Boot ID | 说明 |
|---:|---|---|
| 1-8 | `AA <板号>` | `AA 01` … `AA 08` |
| 9 | `AA 01` 或 `AA 09` | 仅看 `io_version` 的**第一个字符**是否为 `'1'` |
| 10 | `AA 0A` | 安全板 |
| 11 | `AA 01` | 电源板按 ID 1 进入 Boot |
| 12 | `AA 01` | 基板按 ID 1 进入 Boot |

因此，旧文档中“id ≥ 9 统一用 1”的概括**不准确**：实际是末端板按 `io_version[0]` 二选一，安全板用 0x0A，电源/基板用 1。`io_version` 由生产工具传入 `get_tgpio_version()` 的返回字符串（`robot_test_cmd.py:912-919`），不是末端包文件名。

**判定依据确认（2026-12-02）：**

已由代码和生产配置确认：

- 规则是**字符串首字符判断**，不是版本大小比较：`io_version[0] == '1'` → `AA 01`，其余 → `AA 09`。
- `io_version` 来自 `get_tgpio_version()` 的返回字符串（`robot_test_cmd.py:912-919`）。生产自动选包路径同时用 `io_version[0]` 与包版本 major 匹配（`robot_test_cmd.py:567-582`）。
- 生产配置中的末端板版本基线（`config.py:77-80`）：
  - `last_tgpio_version='1.2.0'`：旧 tgpio 板；
  - `last_end_io_version='2.6.0'`：1300 末端板；
  - `last_lite6_end_io_version='3.1.0'`、`last_850_end_io_version='3.1.6'`：新版末端板。
  因此 1.x 对应旧版，2.x/3.x 对应新版，与代码分支一致。

旧代码的实际行为与边界：

| `io_version` | 旧代码 Boot ID | 说明 |
|---|---|---|
| `"1.x.y"` | 1（`AA 01`） | 旧版 tgpio 板 |
| `"2.x.y"` / `"3.x.y"` | 9（`AA 09`） | 1300 / Lite6 / 850 新版 |
| `"*.*.*"` | 9（`AA 09`） | **危险**：读取失败也会走新版分支 |
| `None` / `""` | 抛异常 → 单板失败 | `start_upgrade_single` 捕获后返回 `False` |
| `"10.x.y"` | 1（`AA 01`） | 首字符判断的边界缺陷；新项目不应沿用 |

仍未实机确认：

- `AA 01` 是否真能让 V1.x 板进入 Boot、`AA 09` 是否真能让新版板进入 Boot；
- 两个 Boot ID 对调时是否会进入错误状态或损坏板卡；
- 电源板/基板使用 ID 1 的复位/Boot 帧是否在所有 DG1000 硬件版本上成立。

实机验证前置条件：需要一块已知 V1.x 末端板和一块已知新版末端板；在维护窗口、急停释放、授权使能、恢复流程确认后，分别读取 `get_tgpio_version()` 并执行 Boot 进入测试。当前 `192.168.1.76` 为 XS1303、急停 IO 触发（err=2），`get_tgpio_version()` 返回 `(10, '*.*.*')`，无法判定；本次未执行任何 Boot、串口、烧写或驱动切换操作。

新项目建议规则：解析 `major.minor.revision`；`major == 1` → Boot ID 1；`major in {2, 3}` → Boot ID 9；其余（含 `*.*.*`、空值、非数字、未知 major）阻断。不得沿用“首字符 == `'1'`”的旧缺陷，也不得让 `*.*.*` 落到 Boot ID 9。

### 5.3 Boot 命令发送时序

`joint_update2.py:187-197`：

1. 软复位帧发送后，将串口波特率从 **2,000,000** 切到 **921,600**。
2. 每 **10 ms** 发送一次 `AA <bootID>`，共 **100 次**（约 1 秒）。
3. 发送期间**不读取、不校验**任何 Boot 响应；不判断是否已进入 Boot。
4. 之后发送 `V`（查版本），`sleep(0.5)`。
5. 发送 `U`（升级），`sleep(1)`。
6. `flushOutput()` + `flushInput()`，然后最多等待 100 次接收字符 `'C'`。

风险：第 6 步的 `flushInput()` 可能丢弃 MCU 在 `sleep(1)` 期间已经返回的 `'C'`；此时只能依赖 MCU 再次发送 `'C'`。`V` 的响应也没有被解析，且很可能被这次 flush 丢弃。

### 5.4 安全板/电源板的额外复位

若本次所有板子成功，且升级列表包含板号 10 或 11，`flash.py:178-183` 会：

1. `sleep(4)`（源码注释写“2 秒”，实际是 4 秒）；
2. 打开 `/dev/ttyAMA3`（2,000,000 波特率），向板号 10 写 `SOFTWARE_RESET_CMD_LIST[9]`；
3. 打开 `/dev/ttyAMA4`（2,000,000 波特率），向板号 11 写 `SOFTWARE_RESET_CMD_LIST[0]`（即 ID 1 复位帧）；
4. 再 `sleep(4)`，然后返回。

每个端口的打开/写入异常都被 `send_reset_for_safe_and_pwr()` 内部捕获，只记录日志，不影响已经计算出的 `ALL_SUCCEED_FLAG:T`。两个串口都没有设置写超时。

## 6. 串口与 YMODEM 参数

### 6.1 串口

| 参数 | 值 |
|---|---|
| 业务波特率 | 2,000,000 |
| Boot 波特率 | 921,600 |
| 串口对象 | `serial.Serial()`，仅设置 `port` 和 `baudrate`；未设置 `timeout`、字节位、校验、停止位、流控 |
| 读超时 | **无**（pyserial 默认 `timeout=None`，阻塞读） |

因此：`YMODEM.send(..., timeout=15)` 的 `timeout` 参数在源码中**从未被使用**；`getc()` 是阻塞的。若 MCU 不返回预期字符，进程可能无限挂起，而不是 15 秒超时。

### 6.2 YMODEM

`ymodem.py` 的已核实参数：

| 项目 | 值 |
|---|---|
| 模式 | `ymodem` → 数据包 **1024 字节**，`STX`（0x02） |
| 头包/结束包 | **128 字节**，`SOH`（0x01） |
| 控制字符 | `SOH=0x01`、`STX=0x02`、`EOT=0x04`、`ACK=0x06`、`NAK=0x15`、`CAN=0x18`、`C=0x43` |
| 头包内容 | UTF-8 文件名 + `0x00` + 十进制文件大小 + `0x20`，补 `0x00` 到 128 字节 |
| 数据填充 | `0x1A` 补到 1024 字节 |
| 包序号 | `seq`，取反字节 `0xFF - seq` |
| CRC | CRC-16/XMODEM（CCITT-0，poly 0x1021，init 0），**高字节先发** |
| `retry` | 20 |
| 超时 | 参数存在但未使用；实际无读超时 |
| 结束序列 | 数据结束后发 `EOT`，等 `ACK`；再发空头包（SOH + 128×`0x00` + CRC），等 `ACK`；成功返回 `True` |
| 中止 | `abort()` 连发两次 `CAN` |

旧实现的非标准行为（不得直接照搬）：

- 收到 `ACK` 后若没有紧跟 `'C'`，只记录 warning 并继续，不终止；
- 数据包等待 `ACK` 时，收到非 `ACK` 只累加 `error_count`，**不会立即重发**；累计超过 20 次才 abort；
- `start_upgrade_single()` 在 `finally` 中 `return ret`，会吞掉 `finally` 内回调抛出的异常；
- YMODEM 结束后 `read_all().decode("utf-8")` 使用严格解码，非 UTF-8 响应会抛异常并转为失败；
- 无论 YMODEM 成功与否，只要流程走到最后，都会发送 `M`（重启）；
- `start_upgrade_multi()` 未被 `flash.py` 使用，且其 TGPIO/CGPIO 分支仍把 `servo_bin_file` 当目标文件传入，属于旧实现缺陷，不得作为移植依据。

## 7. `ALL_SUCCEED_FLAG` 输出条件

`flash.py:191-193` 在 `finally` 中输出：

```
[JointUpgrade] ALL_SUCCEED_FLAG:T
或
[JointUpgrade] ALL_SUCCEED_FLAG:F
```

判定逻辑：

| 结果 | 条件 |
|---|---|
| `T` | `servo_ids` 非空；`_flash()` 返回 `True` |
| `F` | `servo_ids` 为空；目标 `.ko` 不存在；任一 `start_upgrade_single()` 返回 `False`；`_flash()` 内抛出异常 |

`_flash()` 返回 `True` 需要：

1. `/lib/modules/$(uname -r)/kernel/drivers/tty/serial/amba-pl011_official.ko` 存在；
2. 每块请求的板子都有非空目标文件，并完成 YMODEM：收到初始 `'C'`、头包 `ACK`、所有数据包 `ACK`、`EOT` 后 `ACK`、空头包后 `ACK`；
3. 循环中没有任何一块板返回 `False`。

它**不能证明**：

- `rmmod` / `insmod` / `chmod` / `kill` 成功（返回码未检查）；
- `V` 查询成功或 Boot 确实进入；
- `U` 被 MCU 接受；
- 文件已真正写入 Flash、校验通过；
- `M` 重启被接受、板卡已重启；
- 烧写后版本等于目标版本；
- 安全板/电源板的额外复位命令发送成功（`send_reset_for_safe_and_pwr()` 逐项捕获异常，只记日志，不影响已计算的 `success`）。

补充事实：

- `ALL_SUCCEED_FLAG` 是 `logger.info` 级别。`ymodem.py:7` 在 import 时调用 `logging.basicConfig(level=DEBUG, ...)`，因此当前工具默认会把 INFO 输出到 stderr；如果调用方已把 root logger 配置为高于 INFO，标记可能不输出。新项目必须显式配置日志，不能依赖这个 import 副作用。
- 每块板还会输出 `SINGLE_SUCCEED_FLAG:{T|F},{id}`（`flash.py:173`），其中板号 11 被显示为 1。
- 生产工具 `firmware.py:1098-1109` 只在 stdout/stderr 行中查找 `ALL_SUCCEED_FLAG:` 并判断 `tmp[-1] == 'T'`；它**没有在最终结果中检查 `status`/退出码**，且一旦看到 T 就不再重置为 F。新项目应按 `docs/DRIVER_FLASH.md` 的要求同时检查退出码。

## 8. 本次静态阅读发现的阻塞项/缺陷

| # | 问题 | 影响 | 处理建议 |
|---|---|---|---|
| 1 | 归档内 `.ko` 与 `flash.py` 查找路径不一致，且无部署步骤 | 若 DG1000 未预置该路径，所有烧写在第一步就失败 | 向平台/生产确认镜像是否预置，或提供经过验证的复制步骤 |
| 2 | 驱动切换、kill、chmod 命令返回码全部未检查 | 可能带着错误驱动/权限进入串口操作，误判为可继续 | 新实现必须逐条检查退出码并中止 |
| 3 | 失败后不恢复 `amba-pl011` 和被杀进程 | 控制器可能停留在不可用状态 | 必须取得硬件团队确认的恢复流程，不能猜 |
| 4 | 串口无读超时，YMODEM `timeout=15` 未使用 | MCU 无响应时进程可能永久挂起 | 新实现必须使用有限超时；Ctrl+C 仍按安全边界处理 |
| 5 | 发 `U` 后 `sleep(1)` 再 `flushInput()` | 可能丢弃提前到达的 `'C'` | 实机确认 `C` 是否重复发送；新实现不应盲目 flush |
| 6 | `io_version` 不可用（`None`/空/`*.*.*`）时 `io_version[0]` 可能抛异常或选错 Boot ID | 末端板烧写失败或被当作新版 | 读取后校验 `ret == 0` 且版本可解析，不能用 `*.*.*` 猜 Boot ID |
| 7 | `axis`、`is_hardreboot`、`hard_reboot_times` 在单板路径未使用 | 生产工具的软/硬重试区分在本版本中无效 | 实机确认生产 tar 是否同版本；新项目仍坚持 `flash_retry=0` |
| 8 | 板号 8 需要 `ft_app.bin`，现行生产工具不上传该文件，且 8 不在执行列表 | 板号 8 路径不可用 | 确认板号 8 是否在范围内；若在，补齐上传契约 |
| 9 | `ALL_SUCCEED_FLAG:T` 只代表 YMODEM 完成 | 不能证明 Flash 写入/重启/版本正确 | 烧写后必须重新读取版本，且按失败处理任何不确定结果 |
| 10 | 生产 wrapper 只解析标记，不检查退出码 | 与文档“双判据”要求不符 | 新项目落地时补退出码判据和回归测试 |
| 11 | 生产工具全部模块未勾选时仍会 `reboot()` | 违反“全部跳过不重启” | 新项目必须显式返回 `NO_UPGRADE_REQUIRED` 且跳过重启 |

### 8.1 从 `xarm_new_product_tool` 复核“新增阻塞项”的结果

复核范围：`handlers/tools/firmware.py`、`command/robot_test_cmd.py`、`common/transport/ssh.py`、`config.py`，以及备份 `D:\python\_backup_xarm_20261202` 中的旧版实现。**以下结论是“生产代码实际做了什么”，不是硬件协议验证。**

| 新增阻塞项 | 生产项目中的证据 | 能确认的答案 | 仍未关闭的部分 |
|---|---|---|---|
| `.ko` 部署路径 | 客户端 `firmware.py` 全文没有 `rmmod` / `insmod` / `modprobe` / `pl011` 命令；`decompression_flash_tool()` 只执行 `tar -xhvf /home/uf/tmp-joint-flash-tool` 后删除压缩包（`firmware.py:690-699`）；控制器端切换逻辑在归档 `flash.py:104-127`。归档内 `.ko` 位于 `joint_lite6_flash_tool/drivers/`；`flash.py:89-94` 只检查 `/lib/modules/$(uname -r)/kernel/drivers/tty/serial/amba-pl011_official.ko` 是否存在，第 88 行还保留了指向归档内路径的注释 | **生产客户端不直接处理 `.ko`，只负责上传、解压并调用控制器端 `flash.py`；生产项目没有任何复制/安装/加载 `.ko` 的步骤。** 若现场能正常烧写，只能说明 DG1000 镜像已预置该路径；仅凭代码不能证明 | 需在 DG1000 上执行 `test -f /lib/modules/$(uname -r)/kernel/drivers/tty/serial/amba-pl011_official.ko` 并记录 `uname -r`；若不存在，必须由平台提供部署步骤 |
| 失败后的驱动/服务恢复 | 控制器端 `flash.py:104-127` 依次执行 `kill`、`rmmod amba-pl011`、`insmod <ko>`、`chmod`；`run_cmd()` 用 `os.popen()` 只读输出、**不检查返回码**（`flash.py:12-17`）。`finally` 只输出 `ALL_SUCCEED_FLAG`，不恢复驱动/服务（`flash.py:191-193`）；`joint_update2.py:251-252` 只关闭串口。客户端 `firmware.py:1172-1177` 返回 `all_succeed`；`robot_test_cmd.py:922-926` 仅在 `all_succeed` 为真时调用 `reboot()`，失败返回 `-10`；`reboot()` 只是 `sudo reboot`（`firmware.py:428-447`） | **生产项目没有失败恢复逻辑。** `rmmod` 成功后若 `insmod` 失败，`flash.py` 不会中止或回滚，仍继续 chmod/串口流程；失败后控制器停留在“固件进程已杀、官方串口驱动可能未载入”的状态。生产工具不会自动恢复，也不重启 | 需平台/硬件团队确认失败后允许的恢复步骤（是否只能整机重启、是否需要重新加载哪个驱动、服务是否会自动拉起）。新项目仍不得自动恢复 |
| 串口/命令超时 | `joint_update2.py` 的 `serial.Serial()` 未设置 `timeout`；`YMODEM.send(timeout=15)` 的参数未被使用；生产 wrapper 的 `SSHTransport.exec_command()` 也没有默认超时，`stdout.readlines()` 会无限等待（`ssh.py:180-233`），调用处未传超时（`firmware.py:1089`） | **两层都没有安全超时。** 生产项目不能作为超时参数来源；MCU 无响应时既可能卡在串口，也可能卡在 SSH 读取 | 新项目必须自行定义单包、整文件、单板命令和整机流程的超时；具体数值仍需实机测量 |
| `io_version` 为空/`None` | SDK `get_tgpio_version()` 返回 `(code, "x.y.z")`；读取失败时版本通常为 `'*.*.*'`，不是空串（`xarm/x3/gpio.py:50-81`）。生产工具的自动选包路径检查 `io_ret != 0` 和 `if io_version:`（`robot_test_cmd.py:567-582`），但真正调用烧写时忽略 `io_ret`，直接传值（`robot_test_cmd.py:912-919`） | **自动选包路径对末端板有 `io_ret`/非空保护；手动选文件路径没有。** `'*.*.*'` 会被 `flash.py` 当作“非 `'1'`”而选择 Boot ID 9，不能证明是正确版本 | 新项目必须对末端板要求 `ret == 0` 且版本匹配 `\d+\.\d+\.\d+`；不可用版本直接阻断，不得用 `*.*.*` 猜 Boot ID |
| 板号 8 / `ft_app.bin` | 现行 `firmware.py:1002` 只取 `range(1, 8)` 与 `servo_ids` 的交集；没有 `ft_bin_file` 参数，也没有 8 的上传分支；`all_sid_list` 只加入 1-7、9、10、11、12（`firmware.py:1053-1062`）。旧备份 `firmware.py:780-787, 814` 才有 `ft_app.bin`/板号 8 | **板号 8 不在现行生产工具的烧写范围。** 当前生产工具不会上传 `ft_app.bin`，也不会调用板号 8；`flash.py` 内残留的 8 分支没有可用文件 | 需求方需明确 FT 是否属于本项目范围。若不包含，文档应标记“不支持”；若包含，必须补 `ft_app.bin` 的包规则、上传和验收 |
| 生产现场 tar 哈希 | 已安装生产工具、生产资源目录与生产 `resources.zip` 内同路径条目均为 28,230 bytes，SHA256 `4ff286cfb0a134a9018bed9cf2917accd4988a3110e29f1e5a9c7d9e74e709dc`；本仓库 `tools/arm_tool.tar.gz` 同哈希 | **已核对一致。** 已安装生产工具、生产资源目录和生产分发包中的 `arm_tool.tar.gz` 均与本仓库样本字节一致 | 控制器上已解压的 `flash.py` 如需可再现场抽检；tar 来源已一致 |
| 跳过退出码/重试策略 | 生产工具是 WebSocket 命令，成功 `0`、失败 `-10`、参数/资源错误 `-2` 至 `-8`、异常 `-9`；没有“跳过”状态或跳过退出码（`robot_test_cmd.py:760-931`）。它按 `soft_reboot_max_retry_times=3` + `hard_reboot_max_retry_times=2` 发起 5 次调用（`config.py:107-109`、`firmware.py:1046-1082`），但本 tar 的 `flash.py` 不使用第 3/4 参，5 次实际相同。**全部模块未勾选时 `all_sid_list` 为空、`all_succeed` 仍为 `True`，调用方随后仍会 `reboot()`** | 生产项目没有可复用的跳过退出码语义；其“5 次重试”和“全未选也重启”都不能带入新项目 | 新项目按 `UPGRADE_FLOW.md §7` 的已确认约定执行：正常跳过/`NO_UPGRADE_REQUIRED` 返回 `0` 且不重启，失败/阻断/停止返回 `1`，配置/资源错误 `2`；`flash_retry=0` |

补充：现行生产工具在 `servo_ids` 含板号 8 时，`ret_dict[8]` 会保持 `succeed=False`，但 8 不在 `all_sid_list` 中，`all_succeed` 不会因此变为 `False`，最终可能错误地返回成功并重启。该路径当前不可达（生产不传 8），但新项目不得复制这种“结果字典与成功标志不一致”的写法。

### 8.2 DG1000 实机只读确认（2026-12-02）

在 DG1000 上以 `uf` 用户执行只读命令；**未执行** `sudo`、`rmmod`、`insmod`、串口或 YMODEM 操作。

| 项目 | 实测值 |
|---|---|
| `uname -m` | `aarch64` |
| `uname -r` | `5.10.110-rt65-v8-v1.0.2+` |
| OS | Debian GNU/Linux 11 (bullseye) |
| 目标路径 | `/lib/modules/5.10.110-rt65-v8-v1.0.2+/kernel/drivers/tty/serial/amba-pl011_official.ko` |
| `test -f` | 存在（`RESULT=PRESENT`） |
| 大小 / 时间 | 44,000 bytes / 2023-09-26 |
| SHA256 | `dad86ba2b8010f505abcbeddf3eef393605ddf45cc6a855db6dc29e3db46b5f4` |
| `vermagic` | `5.10.110-rt65-v8-v1.0.2+ SMP preempt_rt mod_unload modversions aarch64` |
| `.modinfo` | `name=amba_pl011_official`，`license=GPL`，`srcversion=E13D6B57756F2640D139E91` |
| 当前 `lsmod` | `amba_pl011`（标准模块，非 `amba_pl011_official`）已加载；官方模块在检查时未加载 |

**归档内 `.ko` 对比**：

| 项目 | 归档值 |
|---|---|
| 大小 | 47,064 bytes |
| SHA256 | `841566a2a26acca1097e8c013aba281e23680cb953e789ab621f62c1866bd560` |
| `vermagic` | `5.10.92-rt60-v8-v1.0.1+ SMP preempt_rt mod_unload modversions aarch64` |

结论：

1. **DG1000 镜像已预置目标 `.ko`，路径正确，`vermagic` 与当前内核完全匹配。** 生产工具不复制归档 `.ko` 的行为可以解释为依赖镜像预置。
2. **归档内 `.ko` 面向旧内核 `5.10.92-rt60-v8-v1.0.1+`，不能部署到该 DG1000。** 即使复制到目标路径，`insmod` 也会因 `vermagic` 不匹配失败；而 `flash.py` 不检查 `insmod` 返回码，会继续进入 Boot/YMODEM，造成误判。
3. **文件存在且 `vermagic` 匹配不等于已加载验证。** 本次未执行 `rmmod`/`insmod`；控制器上当前加载的是标准 `amba_pl011`。加载验证仍需维护窗口和平台确认的恢复流程。
4. 新项目预检必须校验：路径存在、`vermagic` 与 `uname -r` 一致、模块名/架构正确；不能只做 `test -f`。

### 8.3 生产 `arm_tool.tar.gz` 哈希核对（2026-12-02）

本次只做读取，不修改生产资源。核对结果：

| 来源 | 路径 | 大小 | SHA256 |
|---|---|---:|---|
| 本仓库样本 | `D:\python\xarm-batch-upgrader\tools\arm_tool.tar.gz` | 28,230 | `4ff286cfb0a134a9018bed9cf2917accd4988a3110e29f1e5a9c7d9e74e709dc` |
| 生产资源目录 | `\\192.168.1.19\releases\QA_Data\resources\tools\driver_update\arm_tool.tar.gz` | 28,230 | `4ff286cfb0a134a9018bed9cf2917accd4988a3110e29f1e5a9c7d9e74e709dc` |
| 生产分发包 `resources.zip` 内条目 | `resources/tools/driver_update/arm_tool.tar.gz`（`resources.zip` 本身 386,990,921 bytes） | 28,230 | `4ff286cfb0a134a9018bed9cf2917accd4988a3110e29f1e5a9c7d9e74e709dc` |
| 已安装生产工具 | `C:\Program Files\UFACTORY 生产工具\resources\tools\driver_update\arm_tool.tar.gz` | 28,230 | `4ff286cfb0a134a9018bed9cf2917accd4988a3110e29f1e5a9c7d9e74e709dc` |
| 本机生产工具构建资源（旁证） | `D:\rust\xarm-tool\src-tauri\target\debug\resources\tools\driver_update\arm_tool.tar.gz` | 28,230 | `4ff286cfb0a134a9018bed9cf2917accd4988a3110e29f1e5a9c7d9e74e709dc` |

结论：

1. **已安装生产工具、生产资源目录与生产分发包中的 `arm_tool.tar.gz` 均与本仓库样本字节一致。**
2. `xarm-tool` 的 `src-tauri/src/commands/driver.rs` 使用 `resources/tools/driver_update`，`src-tauri/src/commands/request.rs` 下载 `\\192.168.1.19\releases\QA_Data\resources.zip`；安装目录与两条生产路径均与本仓库样本一致。
3. 因此，本仓库对 `flash.py` 的静态分析可继续适用于生产 tar；没有发现生产 tar 漂移。
4. **限制**：本次没有读取控制器上已解压的 `/home/uf/joint_lite6_flash_tool/flash.py`。生产流程解压后会删除上传的 tar，因此现场不一定保留 `arm_tool.tar.gz`；如需确认解压副本未被改动，可在维护窗口对 `flash.py` 计算 SHA256，与 §1 的 `5288ca47...` 比较。

### 8.4 DG1000 + XS1305 目标组合 SDK 实机采样（2026-12-02）

方法：PC 侧使用 xArm SDK `1.18.11`，通过 TCP 30000 连接 `192.168.1.76`，只读取属性和调用只读接口；**未调用** `motion_enable`、`set_state`、`set_mode`、复位、串口、YMODEM 或任何写接口。采样时控制器处于急停 IO 触发状态，因此关节/末端版本读取无效。

| 项目 | 实测值 | 说明 |
|---|---|---|
| SDK 连接日志 | `ROBOT_IP: 192.168.1.76, VERSION: v2.7.110, PROTOCOL: V1, DETAIL: 7,7,XS1303,DG1000,v2.7.110` | SDK 1.18.11 |
| `xarm.version_number` | `(2, 7, 110)` | 与日志 `v2.7.110` 一致 |
| `arm.get_version()` | `(0, "7,7,XS1303,DG1000,v2.7.110")` | 版本串中的 SN 字段只有 `XS1303` |
| `xarm.sn`（连接后、未调 `get_robot_sn`） | `"XS1303"` | **短型号字段，不是 14 位 SN** |
| `arm.get_robot_sn()` | `(0, "XS130308B22L06")` | 14 位完整机械臂 SN |
| `xarm.sn`（调用 `get_robot_sn` 后） | `"XS130308B22L06"` | 属性被更新为完整 SN |
| `xarm.control_box_sn`（前/后） | `"DG1000"` → `"DG100022050L01"` | 同样先短型号、后完整 SN |
| `xarm.axis` | `7` | |
| `xarm.device_type` | `7` | |
| `xarm.state` | `4` | 采样时状态 |
| `get_err_warn_code()` | `(0, [2, 0])` | 控制器错误码 2 = 急停 IO 触发；警告 0 |
| `get_servo_version(1)` | `(10, "*.*.*")` | code 10 = `INVALID` |
| `get_servo_version(8)` | `(10, ["*.*.*", ×7])` | `servo_id > axis` 时 SDK 读取全部 7 轴；全部无效 |
| `get_servo_debug_msg()` | 7 个关节 `status=3, code=0` | SDK 在 `status == 3` 时直接返回 `*.*.*` |
| `get_tgpio_version()` | `(10, "*.*.*")` | 未取得末端板版本；可能受急停/未使能或末端板未就绪影响，需正常状态复采 |
| `arm.get_power_board_version()` | `(0, [5, 6, 11, 5, 6, 15])` | 按生产代码口径：电源 `5.6.11`（`v[:3]`），安全 `5.6.15`（`v[3:]`） |
| `uname -m` | `aarch64` | 本次未重新执行；沿用 §8.2 同机只读结果 |
| 18330 探测 | TCP open；发送 `UFACTORY` 后返回 128 bytes 非空 | 与生产 `is_new_password()` 的“非空即 True”判定一致；未解密、未使用任何凭证 |
| 18330 HTTP 探测 | 最小 `GET / HTTP/1.0` 无响应 | 该端口不是普通 HTTP；仅按生产探测方式确认 |

结论：

1. **本次采样的实机不是 XS1305。** 完整 SN `XS130308B22L06` 的前六位为 `XS1303`，与 `UPGRADE_FLOW.md` 允许的 `XS1305` 前缀不一致。该结果不能用于确认 XS1305 的 `axis`/`device_type`，也不能把 XS1305 标记为已实机验证。`axis=7`、`device_type=7` 只代表这台 XS1303。
2. **`xarm.sn` / `xarm.control_box_sn` 存在“短型号→完整 SN”陷阱。** 连接后、未调用 `get_robot_sn()` 时，属性返回 `XS1303`/`DG1000`；调用 `get_robot_sn()` 后才变为 `XS130308B22L06`/`DG100022050L01`。新项目读取身份必须调用 `get_robot_sn()`（或直接使用其返回值），不能依赖连接后的初始属性；否则 14 位 SN 校验和唯一性判断都会失败。
3. **采样时控制器处于急停状态。** `get_err_warn_code()` 返回错误码 2（急停 IO 触发），`state=4`，7 个关节 `status=3`。因此 `get_servo_version()` 和 `get_tgpio_version()` 返回的 code 10 + `*.*.*` 是**无效值，不是版本号**；不能用它推断 Boot ID、包版本或“设备无此板卡”。有效采样必须在急停释放、由授权人员使能后重新执行；新工具不得自动清除急停或自动使能。
4. **电源/安全版本可读。** `get_power_board_version()` 返回 `[5,6,11,5,6,15]`，按生产代码口径为电源 `5.6.11`、安全 `5.6.15`。该读取不依赖急停状态。
5. **18330 是“新密码”探测口。** 发送 `UFACTORY` 返回 128 bytes 非空，说明生产 `is_new_password()` 会判为 True；本次没有解密、没有使用任何凭证，也没有据此执行 SSH。
6. `uname -m` 仍以 §8.2 的 `aarch64` 为准；本次因无非交互 SSH 凭证路径，未重复执行 `uname`。

### 8.5 XF/XI/XS1305 轴数映射确认（2026-12-02，SDK 源码 + 实机一致性）

方法：阅读 xArm SDK `1.18.11` 源码，与 §8.4 的实机采样交叉核对；本次只读，未写设备。

| 证据 | 内容 | 结论 |
|---|---|---|
| SDK `xarm/x3/xarm.py:1840` | `axis_map = {5: 'F', 6: 'I', 7: 'S'}` | 标准 xArm SN 第二字符与轴数的映射 |
| SDK `xarm/x3/xarm.py:1844` | `valid_xarm = sn[0] == 'X' and sn[1] == axis_map.get(self.axis, '')` | 标准 xArm 必须以 `X` 开头；`XF`=5、`XI`=6、`XS`=7 |
| SDK `xarm/x3/base.py:477-481` | `_check_version()` 把版本串第一段解析为 `_arm_axis` | 运行时轴数的权威来源是控制器返回的 `xarm.axis`，不是 SN |
| 旧代码 `robot_test_cmd.py:276` | `5 if sn[1]=='F' else 6 if sn[1]=='I' or sn[1]=='X' else 7 if sn[1]=='S'` | 与 SDK 规则一致；额外的 `sn[1]=='X' → 6` 分支 SDK 不支持 |
| §8.4 实机 | SN `XS130308B22L06`，`sn[0:2] == 'XS'`，`xarm.axis == 7` | 与 `XS → 7` 一致 |

结论：

1. **轴数映射确认：`XF1305` → 5 轴，`XI1305` → 6 轴，`XS1305` → 7 轴。** 前六位中的 `1305` 是系列/代际代号，不表示轴数；轴数由 SN 第 2 个字符（`F`/`I`/`S`）决定。`XS1305` 与已采样的 `XS1303` 同属 `XS` 前缀，因此为 7 轴。
2. **不移植旧代码的 `sn[1] == 'X' → 6` 分支。** SDK 的标准 xArm 规则只接受 `XF`、`XI`、`XS`；`XX` 或其他第二字符应阻断，不能猜测为 6 轴。
3. **运行时必须以 `xarm.axis` 为准，SN 映射只作交叉校验。** SDK 的 `_check_version()` 从控制器版本串第一段取得轴数；新项目应读取该值，并与 SN 前缀映射比较。两者不一致（例如 SN 为 `XF` 但 `xarm.axis=7`）必须阻断，不得用 SN 覆盖实时值，也不得只用 SN 推导轴数。
4. **XS1305 已于 2026-12-04 完成实机采样（SN `XS130510D43A04`）。** H1–H5 在 XS1305 + DG1000 上通过；2026-12-10 客户确认 XF1305 / XI1305 / XS1305 + DG1000 为正式支持组合。Boot ID 等剩余核验项仍按 `docs/HARDWARE_TESTS.md` 跟踪。

### 8.6 驱动 BIN 样本与生产原件哈希比对（2026-12-03）

移植 `drivers/package_rules.py` 时，用本仓库 `packages/driver/` 下四类真实样本与已安装生产工具
`C:\Program Files\UFACTORY 生产工具\resources\software_and_drivers\driver_firmware\` 的同名文件逐个
比对，只做本地 `sha256sum`/`stat`，未连接设备。2026-12-03 复核对全部四类**逐一重新计算**：

| 模块 | 文件 | 本仓库 | 生产原件 | 结论 |
|---|---|---|---|---|
| 关节 | `ServoGD32F425App_V5.0.19_debug_20261103.bin` | 122,104 B / `720178fd...` | 122,104 B / `720178fd...` | **一致** |
| 末端 | `xArmEndIOApp_V3.1.7_debug_20260811.bin` | 52,724 B / `e628715e...` | 52,724 B / `e628715e...` | **一致** |
| 安全 | `xArmSafeApp_V5.6.15_debug_20260506.bin` | 49,196 B / `c88abebf...` | 49,196 B / `c88abebf...` | **一致** |
| 电源 | `xArmPwrApp_V5.6.11_debug_20250703.bin` | 62,280 B / `5c202c5d...` | 62,280 B / `5c202c5d...` | **一致** |

生产目录里另有 `ServoGD32F425App_V5.0.14_debug_20251128.bin`（114,972 B），说明生产同时保留旧版本；
本仓库没有这个文件。这也是 `drivers/package_rules.py` 必须"精确版本唯一匹配"而不是"取最高版本"的
现实依据。

> **更正记录（2026-12-03）**：本节初版曾记录"电源 BIN 与本仓库不一致（62,272 B / `2ab45a8a...`
> vs 62,280 B / `5c202c5d...`）"。复核后确认该结论**不成立**——仓库内该文件的当前内容与生产原件
> 完全相同（mtime 2026-11-26，早于本次会话）。初版记录的哈希来自一次中途状态（期间对
> `packages/driver/end_io/` 做过目录改名，无法排除当时读到的是临时/陈旧副本）。
> **结论**：四类驱动 BIN 均与生产原件一致，不存在需要替换的包。
>
> 这次更正保留在本节而不是删掉，是因为它记录了一个教训：**哈希比对必须能复现**。
> 单次读数不足以支撑"发现缺陷"的结论，尤其是期间刚动过目录结构时。

## 9. 与现有文档的差异及回写

已回写：

- `docs/DRIVER_FLASH.md` §0/§3/§4/§6/§7/§9：串口节点、Boot ID、驱动命令、超时和恢复限制。
- `docs/MODULES.md` §6：第 6/9/10 项状态。
- `docs/REUSE_MAP.md` §7.2/§12：工具已获取、ARM 映射以 `flash.py` 为准。
- `docs/TASKS.md` Phase 0：第一项标记完成，并登记新的待确认项；生产项目复核结果已回写。
- `docs/DRIVER_FLASH.md` §0/§7/§9：补充“生产项目不部署 `.ko`”“失败无恢复”“全未选仍会触发重启”等事实。
- 2026-12-02：DG1000 实机只读确认 `.ko` 预置、`vermagic` 匹配；归档 `.ko` 面向旧内核，不可部署。见 §8.2。
- 2026-12-02：生产资源目录与生产 `resources.zip` 中的 `arm_tool.tar.gz` 均与本仓库样本同哈希。见 §8.3。
- 2026-12-02：DG1000 SDK 只读采样；实机完整 SN 为 `XS130308B22L06`（前缀 `XS1303`，**不是 XS1305**），急停 IO 触发，关节/末端版本无效，电源/安全版本为 `5.6.11`/`5.6.15`。见 §8.4。
- 2026-12-02：SDK 源码确认 `XF/XI/XS1305` 轴数映射（5/6/7），旧代码 `sn[1]=='X' → 6` 分支不移植；XS1305 实机仍待采样。见 §8.5。
- 2026-12-02：确认末端板 Boot ID 判定依据（1.x→`AA 01`，2.x/3.x→`AA 09`），并记录 `'*.*.*'` 误选 9、`10.x` 误判 1 两个旧代码边界；实机 Boot 进入仍未验证。见 §5.2。
- 2026-12-03：四类驱动 BIN 样本与生产工具同名原件逐个比对；关节/末端/安全一致，**电源 BIN 不一致**（62,272 B vs 62,280 B），差异原因未确认，交付前须换用生产原件。见 §8.6。

仍然没有实机证据的内容，一律不得在代码中写成“已验证协议”。

## 10. 下一步（仍需实机）

1. **XS1305 采样仍未完成。** 2026-12-02 在 `192.168.1.76` 采到的完整 SN 为 `XS130308B22L06`（前缀 `XS1303`，不是 `XS1305`），且控制器急停 IO 触发（err=2）、关节 `status=3`，`get_servo_version(8)`/`get_tgpio_version()` 均返回 code 10 `*.*.*`。已取得 `version_number=(2,7,110)`、`axis=7`、`device_type=7`、电源/安全 `5.6.11`/`5.6.15`、18330 返回 128 bytes；详见 §8.4。轴数映射本身已由 SDK 源码确认（§8.5，`XS1305` 按 `XS` 前缀为 7 轴）；仍缺的是 XS1305 的实机版本、`device_type` 和 Boot ID 采样。仍需在**真正的 XS1305、急停释放且授权使能**的条件下重采关节/末端版本。
2. DG1000 `.ko` 预置已确认（见 §8.2）：路径存在、`vermagic` 与 `uname -r` 一致。下一步仅在维护窗口验证加载；归档内 `.ko` 面向旧内核，禁止复制。加载前需平台确认失败恢复流程。
3. 确认末端板 `io_version` 与 Boot ID 的实际对应关系；确认安全/电源/基板的复位帧 ID。
4. 实机抓取一次完整 `flash.py` 的 stdout/stderr，核对 `ALL_SUCCEED_FLAG` 的实际输出位置和退出码。
5. 向平台/硬件团队确认失败后的人工恢复流程（是否只能整机重启、服务是否自动拉起），并确认板号 8 是否属于烧写范围。
6. 生产 `arm_tool.tar.gz` 哈希已核对一致（见 §8.3）；如需确认控制器上已解压的 `flash.py` 未被改动，现场对 `/home/uf/joint_lite6_flash_tool/flash.py` 计算 SHA256，与 §1 的 `5288ca47...` 比较。
