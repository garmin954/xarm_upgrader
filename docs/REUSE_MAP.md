# REUSE_MAP.md — 从 xarm_new_product_tool 复用代码地图

> 来源项目：`D:\python\xarm_new_product_tool`（下称"旧项目"，基于 tornado + `GLOBAL` 单例的生产工具）。
> 清理前完整备份：`D:\python\_backup_xarm_20261202`（含已归档的本地 YMODEM 刷写代码）。
> 本文所有行号均已对照 2026-12-02 的工作区核实。

## 0. 先纠正三个前提

| 常见误解 | 核实结果 |
|---|---|
| DG1000 是 x86 控制器 | 旧项目把 `DL*/DG100*` 控制盒识别为 **Lite6 系列 ARM 控制器（aarch64）**（`command/robot_test_cmd.py:448,856`），固件/Studio 用 `*-aarch64-*.tar.gz`，烧写工具用 `arm_tool.tar.gz`。初版只需实现 ARM 路径，x86 路径可后置。 |
| 旧项目里有串口 Boot / YMODEM / 驱动切换实现 | **工作区没有**。现行烧写是把 `arm_tool.tar.gz` 上传到控制器后调用包内 `flash.py`，串口切换、Boot、YMODEM 全在该 tar.gz 里，而它**不在仓库中**。参考实现只在备份目录 `handlers/joint_flash/`（x86 串口节点版）。 |
| 旧项目有 batch / 多 IP / `get_version()` | 都没有。只有一个 `Robot.ip`；固件版本来自属性 `xarm.version_number`，不是方法。 |

## 1. 总览：新模块 → 旧代码 → 复用方式

复用方式分级：**A 直接改造**（逻辑可用，剥离框架依赖即可）／**B 重写**（只借鉴流程与常量）／**C 仅参考**（协议/路径事实，不复制代码）。

| 新项目模块 | 旧代码位置 | 方式 | 必修缺陷 |
|---|---|---|---|
| `infrastructure/ssh/transport.py` | `common/transport/ssh.py` `SSHTransport` (33-560) | A | 见 §2.1 |
| `infrastructure/ssh/command.py` | `ssh.py::exec_command` (180-233)、`remote_cmd.py::_exec_cmds` (131-138) | B | 见 §2.2 |
| `infrastructure/sdk/adapter.py` | `common/gl.py:51`、`command/robot_test_cmd.py:361,391,432` | B | 见 §3 |
| `devices/xarm_controller/identity.py` | `robot_test_cmd.py:259,275-278,440-448,856` | A | 见 §4 |
| `devices/xarm_controller/version_reader.py` | `robot_test_cmd.py::get_board_version` (341-504) | A | 见 §3 |
| `upgrades/firmware/` | `handlers/tools/firmware.py::install_script` (66-153)、`update_firmware` (262-348)、`rewrite_init_script` (350-363) | A | 见 §5 |
| `upgrades/studio/` | `handlers/tools/cmds/remote_cmd.py::install_script` (38-113)、`install_offline` (406-520)、`_get_gz_size`/`_check_size` (358-403) | A | 见 §6 |
| `upgrades/drivers/*` | `firmware.py::flash_joint_lite6_firmware` (943-1183)、`decompression_flash_tool` (690-699) | B | 见 §7 |
| `upgrades/drivers/package_rules.py` | `robot_test_cmd.py::select_board_file` (511-648)、`check_version` (650-745)、`config.py` Board 节 (158-185) | B | 见 §7.3 |
| `infrastructure/serial/ymodem.py` | 备份 `handlers/joint_flash/ymodem.py` | C | 仅 x86 节点，见 §8 |
| `infrastructure/serial/boot_protocol.py` | 备份 `handlers/joint_flash/joint_update2.py` (9-36, 139-228) | C | 见 §8 |
| `domain/version.py` | `handlers/tools/studio.py::compare_version` (342-352) | B | 见 §9 |
| `application/reboot_service.py` | `firmware.py::reboot` (428-447) | B | 无等待/重连逻辑，见 §10 |
| `config/loader.py` | `common/config/parse.py` (204-318) | B | 见 §11 |
| `infrastructure/logging/` | `log/log.py` | B | 见 §11 |
| 设备锁、批次编排、Ctrl+C、复检、结果汇总、CLI/API | — | 新写 | 旧项目无对应实现 |

## 2. SSH 传输层

### 2.1 `SSHTransport`（ssh.py）— 直接改造

可保留的核心：paramiko 连接参数（111-157）、懒加载 `ssh`/`sftp` property（55-74）、`upload()` 的"逐级 mkdir → `sftp.put` → 比对 `st_size`"流程（235-298）、`lstat/listdir/remove/rename/chmod` 等 SFTP 封装（333-560）。

移植时**必须**改掉：

1. `upload()` 第 256/291/296 行直接向 `GLOBAL.Config.report_que` 推 GUI 消息 → 改为返回结果 + 可选进度回调。
2. 第 162-164 行 host key 冲突时**删除用户 `~/.ssh/known_hosts`** → 改为 `RejectPolicy` 或专用 known_hosts 文件，冲突直接报错。
3. 第 121 行硬编码 ARM 控制器默认密码 → 不得复制进代码或文档；改为配置项 / 环境变量 / `getpass`，日志脱敏。
   - **2026-12-04 决策变更**：项目负责人明确要求改为固定密码，两代固件的密码集中放在 `infrastructure/ssh/credentials.py`，不再读取环境变量。该决策有意覆盖 AGENTS.md 第 12/17 条；边界与影响见 `docs/CONFIGURATION.md`。
4. 第 85-109 行 `is_new_password()` 用 TCP 18330 端口探 `UFACTORY` 来区分 ARM/x86 并**顺带切换密码** → 架构探测与认证解耦：架构用 `uname -m`（见 §4），密码只来自配置。
5. `AutoAddPolicy` + `load_system_host_keys` 并用 → 二选一，批量场景建议首次指纹固定。

### 2.2 命令执行 — 重写

`exec_command` 是生成器，`_exec_cmds` 负责把生成器折叠成"最后一个非 0 状态"。问题：

- `sudo` 处理：按 `;` 切分后把 `sudo xxx` 改写为 `echo "<密码>" | sudo -S xxx`（201-205）。脚本正文若含 `;sudo ` 片段会被破坏；密码会出现在 `cmd` 字段并进入日志。
- `self.ssh.exec_command(cmd, **kwargs)` **没传 `timeout`**（212）→ 默认无限等待。
- `repeat_count=3` 只对"抛异常"重试，退出码非 0 不重试（206-233）。
- 生成器被中断时不保证 channel 关闭。

新接口建议（同步、显式超时、不泄露密码）：

```python
@dataclass(frozen=True)
class CommandResult:
    cmd: str            # 已脱敏
    exit_code: int
    stdout: str
    stderr: str
    duration_s: float

class CommandRunner(Protocol):
    def run(self, cmd: str, *, timeout_s: float, sudo: bool = False) -> CommandResult: ...
    def run_script(self, script: str, *args: str, timeout_s: float) -> CommandResult: ...
```

`sudo` 建议通过 `get_pty=True` + 写入密码到 channel stdin，或事先配置免密 sudo；脚本用 SFTP 上传为文件再执行，**不要**用 `echo '<脚本>' > file`（旧做法，`firmware.py:306`、`remote_cmd.py:458`，脚本含单引号即损坏）。

## 3. SDK 适配与版本读取

旧项目 SDK 用法（均为已运行代码）：

| 用途 | 调用 | 返回 | 位置 |
|---|---|---|---|
| 固件版本 | `'.'.join(map(str, xarm.version_number))` | tuple `(2,8,2)` | `robot_test_cmd.py:216` |
| 关节驱动 | `ret, versions = xarm.get_servo_version(8)` | `['x.y.z', ...]` 长度 8，缺失轴为 `'*.*.*'` | `robot_test_cmd.py:361,372` |
| 末端驱动 | `ret, v = xarm.get_tgpio_version()` | str `'x.y.z'` | `robot_test_cmd.py:391` |
| 电源 + 安全驱动 | `ret, v = xarm.arm.get_power_board_version()` | int 列表，**前 3 位=电源，后 3 位=安全** | `robot_test_cmd.py:432,449,482` |
| 机械臂 SN / 控制器 SN | `xarm.sn` / `xarm.control_box_sn` | str | `robot_test_cmd.py:259,433` |
| 轴数 / 机型 | `xarm.axis` / `xarm.device_type` | int | `robot_test_cmd.py:277` |
| Studio 版本 | WS `ws://<ip>:18333/ws` 发送 `get_studio_info`，取 `data.version` | str | `xarm-studio-server/command/info_cmd.py:99-120`；`data.version` 来自 `common/version.py::__version__`，非配置文件 |

要点：

- **需求文档里的 `get_version()` 与"安全/电源取 `get_tgpio_version()` 前三段/后三段"与现有代码不一致**。现有代码用的是 `version_number` 属性和 `arm.get_power_board_version()`。新项目以真实 SDK 返回为准，Phase 0 已用实机采样固定；面向需求方的修正说明见 `docs/REQUIREMENTS_CORRECTIONS.md`。
- `get_servo_version(8)` 固定读 8 个 id，实际轴数用 `xarm.axis` 截取；`'*.*.*'` 视为该轴不存在，不参与升级也不算失败。
- 旧项目**没有任何 `xarm.connect()` 调用**（连接段被注释，`robot_handler.py:424-457`），全局单例 `XArmAPI(do_not_open=True, ...)`（`gl.py:51`）。新项目须自己实现 `XArmAPI(ip).connect()` + `disconnect()`，每台设备独立实例、串行。
- 旧项目读版本前会先 `xarm.clean_error()`（`robot_test_cmd.py:544,566`）。新项目只读不写，建议不要隐式 clean_error，若 `ret != 0` 直接报 `DeviceReadError`。

## 4. 设备身份与架构

旧项目判定逻辑（`robot_test_cmd.py`）：

```python
# 275-278  机械臂 SN → 轴数 / 机型
len(sn) == 14
axis = 5 if sn[1] == 'F' else 6 if sn[1] in ('I', 'X') else 7   # F=Five I=Six S=Seven
# SDK 1.18.11 的规则是 axis_map = {5:'F', 6:'I', 7:'S'}（xarm/x3/xarm.py:1840）
# 旧代码额外的 sn[1] == 'X' -> 6 分支 SDK 不支持，新项目不得移植
device_type = 8 if sn[-4:] == '1250' else xarm.device_type

# 440-448  控制盒类型
islite6controller = control_box_sn[:2] in ['DL', 'DG'] and control_box_sn[2:5] == '100'   # ← DG1000
```

映射到初版范围：`XF1305` → 5 轴，`XI1305` → 6 轴，`XS1305` → 7 轴；控制器 `DG1000` → `islite6controller=True` → aarch64。**轴数映射已由 SDK 源码确认**（`xarm/x3/xarm.py:1840` `axis_map={5:'F',6:'I',7:'S'}`；2026-12-02 XS1303 实机 `XS`+`axis=7` 一致，见 `docs/protocol-confirmation.md §8.5`）。写入 `domain/policies/identity.py` 时必须以 SDK `xarm.axis` 为运行时权威值，SN 映射只作交叉校验；XS1305 实机仍未采样。

架构探测：旧项目唯一依据是 18330 端口响应（`ssh.py:120-125`，有响应=ARM）。新项目建议 `read_architecture()` 用 SSH `uname -m`（`aarch64` / `x86_64`）为主、18330 探测为交叉校验，两者不一致即阻断。

控制盒 SN 为空或 `XX0000` 开头 → 旧项目直接报"请先写入控制盒SN"（`robot_test_cmd.py:434,438,851-854`），新项目同样阻断。

## 5. 固件升级（控制器程序）

| 内容 | 旧位置 | 复用说明 |
|---|---|---|
| 安装脚本 `install_script` | `firmware.py:66-153` | A。参数 `<pkg> <target=/home/uf/xArm> <axis> <device_type>`；解包到 `/tmp/xarmcontroller`；校验包内 `xarm{axis}-type{type}-controller` / `xarm{axis}-controller` / `xArmController` 之一存在，否则 `exit 1`；逐项 `mv` 到 `/home/uf/xArm`；`chmod a+x xarm*-controller`；生成运行文件 `xArmX3-controler`（软链或 cp）；日志 `/home/uf/install_firmware.log`。 |
| 上传 + 执行 | `firmware.py:299-317` | A。包上传为 `/home/uf/xArm/tmp-xArmController`，脚本执行后 `rm -f` 脚本；`status != 0` 即失败。 |
| x86 开机脚本 | `gentoo_start_script` (24-57) + `rewrite_init_script` (350-363) | C。写 `/etc/local.d/gentoo_init.start`，仅 x86。初版 DG1000 为 ARM，**不需要**；保留为 x86 扩展点。 |
| x86 日志包 | `upload_log_file` (401-413) | C。仅 x86。 |
| 包名校验 | `robot_test_cmd.py:64-98` | B。正则 `xarmcontroller-{x86_64\|aarch64}-\d+\.\d+\.\d+\.tar\.gz`，tar 内须含 `xarmcontroller/version.txt`。 |

移植注意：旧脚本用 `echo '...' > file` 写入，新项目改为 SFTP 上传脚本文件；`axis`/`device_type` 必须来自 `read_identity()`，不得使用配置默认值（旧代码 `firmware.py:264-265` 会在参数为空时回退到 `config.Robot.axis`，这是批量场景的危险默认）。`device_type` 对 XS1305+DG1000 的真实取值需实机读取 `xarm.device_type` 确认。

## 6. Studio 升级

| 内容 | 旧位置 | 复用说明 |
|---|---|---|
| 安装脚本 | `remote_cmd.py:38-113` | A。`<pkg> </home/uf/.UFACTORY/xarm>`；`tar -xhf` 两层解包到 `/tmp/linux`；校验 4 个关键文件存在且非空；逐项 `mv`（`config` 目录按文件覆盖）；日志 `/home/uf/install_studio.log`。 |
| 备份/回滚/校验主流程 | `install_offline` (406-520) | A，但需同步化并修 bug（见下）。 |
| 关键文件大小 | `_get_gz_size` (358-381) / `_check_size` (383-403) | A。恢复被注释掉的"包内大小 == 远端大小"比对（400-402）。 |
| x86 守护启动脚本 | `studio_start_script` (22-36) | C。`/etc/local.d/xarmdaemon.start`，仅 x86。 |
| 版本读取 | `get_studio_version` (150-156) | **不移植**。该方法读 `xarm_config.json['version']`，当前固件无此字段；`json.loads(..., encoding=...)` 在 3.9+ 也报错。Studio 主版本改由 WS `get_studio_info` 读取，见 `docs/MODULES.md` 的 Studio 小节。 |

**`install_offline` 移植时的必修项**：

1. **回滚命令缺逗号**（493-497）：三条字符串被 Python 拼成一条 `sudo rm -rf ...` 命令，`-R` 当选项、其余全当路径，结果是新 `software` 与 `software-bak` **一起被删**。拆成三个列表元素。
2. 第 426 行第一处 `_exec_cmds` 返回值未检查 → 备份失败必须中止。
3. `yield self.tool.transport.upload(...)`（414）：`upload` 是同步函数，Tornado 6 下抛 `BadYieldError` → 新项目同步调用，无此问题。
4. 备份清理时机：旧代码在校验通过后**立即** `rm -rf software-bak`（499）。按 MODULES.md 要求改为**重启复检通过后**再清理。
5. 成功后 `get_cmd_path('python3')` 为空仅告警（505-510）→ 升级为阻断或至少写入结果 `warnings`。
6. 离线安装不会更新 `release_config.json`（仅在线流程 `studio.py:272-286` 写）。该文件只影响 `get_studio_info` 的组件版本字段（`xArmCoreVersion` 等），不影响主 `version`。新项目安装后仍写回顶层 `version` 以保持组件元数据一致（参考 `write_config` 348-356），但写回失败只记 `warning`；Studio 复检以 WS `data.version` 为准。

## 7. 驱动烧写（关节 / 末端 / 安全 / 电源）

### 7.1 控制器端烧写工具调用（`flash_joint_lite6_firmware`, 943-1183）— 重写

已验证的调用契约：

```
上传 tools/arm_tool.tar.gz → /home/uf/tmp-joint-flash-tool
sudo rm -rf /home/uf/joint_lite6_flash_tool
tar -xhvf /home/uf/tmp-joint-flash-tool && rm -f /home/uf/tmp-joint-flash-tool     # decompression_flash_tool 690-699
BIN 重命名后上传到 /home/uf/joint_lite6_flash_tool/：
    关节 → uf_servo_app.bin      末端 → io_board_app.bin
    安全 → safe_board_app.bin    电源 → pwr_control_app.bin
逐板执行：
    sudo python3 /home/uf/joint_lite6_flash_tool/flash.py {axis} {board_id} {0|1} {600} {io_version}
        第 3 参：0=软复位进 Boot，1=硬复位（**本 tar 的 flash.py 未使用**）
        第 4 参：hard_reboot_times，默认 600（**本 tar 的 flash.py 未使用**）
        第 5 参：get_tgpio_version() 返回的末端版本字串
成功判据：stdout/stderr 出现 'ALL_SUCCEED_FLAG:T'
板号：1-7 关节，8 FT，9 末端，10 安全，11 电源，12 基板
```

注意：本 tar 的 `flash.py` 未使用第 3/4 参数；生产 wrapper 的“3 软 + 2 硬”实际是 5 次相同调用。另：板号 8 需要 `ft_app.bin`，但现行生产工具已删除 `ft_bin_file` 参数和上传分支，`range(1, 8)` 也只处理 1-7，因此板号 8 不在现行范围。`decompression_flash_tool()` 只解压 tar，不复制归档内的 `drivers/amba-pl011_official.ko` 到 `/lib/modules/...`；DG1000 实机已确认镜像预置目标 `.ko`（`vermagic` 匹配），但归档内 `.ko` 面向旧内核 `5.10.92-rt60-v8-v1.0.1+`，不可部署到 `5.10.110-rt65-v8-v1.0.2+`。生产工具失败时没有驱动/服务恢复，且全部模块未勾选时仍会 `reboot()`，这两点均不得移植。已安装生产工具、生产资源目录与生产 `resources.zip` 中的 `arm_tool.tar.gz` 已核对与本仓库样本同哈希（`4ff286...`，见 `protocol-confirmation.md §8.3`）。

旧代码的问题（新项目不要继承）：重试 3 软 + 2 硬（`config.py:180-181`）违反 `flash_retry=0`；`status` 变量残留（1090-1093）；日志里手动把密码子串替换成 `******`（1095,1103）说明密码会出现在输出中。

### 7.2 串口 / Boot / YMODEM — 仅参考（见 DRIVER_FLASH.md §0）

已获取 `tools/arm_tool.tar.gz` 并通读 `flash.py`；ARM 串口映射、Boot ID、YMODEM 参数、`ALL_SUCCEED_FLAG` 条件见 `docs/protocol-confirmation.md`。备份目录 `D:\python\_backup_xarm_20261202\handlers\joint_flash\` 仍有 x86 版参考实现（`ymodem.py`、`joint_update2.py`），可用于核对协议常量，但不能直接运行于 DG1000。初版继续采用“客户端编排 + 控制器端 `flash.py` 执行”的架构；客户端不自行实现串口协议。

### 7.3 BIN 包选择规则（`select_board_file` 511-648、`check_version` 650-745）— 重写

可提取的规则：

- 文件名 → 版本：`file.split('_')[1][1:]`，即 `XxxApp_V1.2.3_xxx.bin` → `1.2.3`。新项目用严格正则（`_V{major.minor.patch}_`）替代字符串切分。
- 前缀常量（`config.py:158-185`）：关节 `ServoGD32F4`、末端 `xArmEndIOApp`、电源 `xArmPwrApp`、安全 `xArmSafeApp`。
- 目录：机械臂侧（关节、末端）取 `driver_firmware/robot/xArm1305_850`（SN 第 3-6 位 ≥ 1305，`robot_test_cmd.py:825-827`）；控制器侧（安全、电源）取 `driver_firmware/controller/Lite6_Mini_Controller`（`871-873`）。与需求附录 B 的 `xarm1305` / `mini_controller` 目录一致。新项目映射为 `packages/driver/{servo,end_io}/xarm1305` 与 `packages/driver/{safe,power}/mini_controller`。
- major 规则：关节、末端、电源、安全均要求目标包 major == 当前版本 major（`551,575,600,628`）；电源/安全读不到版本时按控制盒 SN 推断 major（`594-625`）→ **新项目禁止**，版本读不到即阻断。
- 同类型多文件取最高版本（`540,563`）→ **新项目禁止**，改为"必须唯一匹配，否则阻断"。

**移植结果（2026-12-03）**：`src/xarm_upgrader/upgrades/drivers/package_rules.py` + `tests/unit/test_driver_package_rules.py`（33 例）。未移植 `distutils.StrictVersion`、`GLOBAL`、按 SN 猜 major。

## 8. 串口协议参考实现（备份目录，仅 x86）

| 文件 | 内容 | 已核实的事实 |
|---|---|---|
| `ymodem.py` | `class YMODEM(getc, putc)` | Ymodem-1K（1024 字节 STX 数据包，128 字节 SOH 头包/结束包）；头包 `name + \x00 + size + \x20` 补 `\x00`；CRC16-**CCITT-0**（poly 0x1021，init 0，表 255-288），**高字节先发**；序号 `0xff-seq` 取反；`retry=20`；EOT 后等 ACK 再发空头包；`abort()` 发两次 CAN。 |
| `joint_update2.py` | `JointUpdate._upload_firmware` (139-228) | 业务波特率 2M（`command/sys_config.py:6`），Boot 波特率 921600；软复位帧 `AA <id> 64 06 07 00 01 <CRC16>`，**CRC16-Modbus（poly 0xA001，init 0xFFFF），低字节先发，覆盖整帧 `AA id 64 06 07 00 01`**（已逐帧反算验证：id=1 → `11 9A`，id=3 → `10 78`，id=9 → `10 D2`）；切 921600 后**每 10 ms 发 `AA <bootID>` 共 100 次**；发 `U`，sleep 1，最多等 100×0.1 s 收 `C`；YMODEM 发送后 `read_all` → sleep 0.5 → 发 `M`。命令字：`U` 升级、`V` 查版本、`O` 离开 boot、`M` 重启。 |
| 同上 | Boot ID 选择 (167) | ARM tar：1-8 用 `AA <id>`；9 在 `io_version[0] == '1'` 时用 `AA 01`，否则 `AA 09`；10 用 `AA 0A`；11/12 用 `AA 01`。旧 x86 参考实现为 id≥9 统一 1，已被 ARM 版细化；实机行为仍待确认。 |
| 同上 | 串口节点 (155-168) | ARM tar：9 → `/dev/ttyAMA2`，10 → `/dev/ttyAMA3`，11 → `/dev/ttyAMA4`，其余（含 1-8、12）→ `/dev/ttyAMA1`；构造参数 `ttyAMA4` 未用于单板路径。x86 参考：9 → `/dev/ttyXR1`，10 → `/dev/ttyXR3`，其余 → `/dev/ttyXR0`，与需求附录 C 的 `/dev/ttyXR4~7` 不一致。 |
| `handlers/fittings/common_modules/crc16.py:63` | `crc_modbus(data)` | 已复用为 `infrastructure/serial/crc16.py`（逐位实现，poly `0xA001`/init `0xFFFF`/反射/低字节在前）。**2026-12-03 与旧函数穷举比对通过**（256 个单字节 + 65,536 个双字节 + 多种长度样本，零差异）。注意旧表名与内容相反：`CRC_TABLE_H` 实为低字节表、`CRC_TABLE_L` 实为高字节表，本实现不复制该表。 |
| `handlers/fittings/arm_instructions/xarm3_hexcmd.py:146-172` | `entry_boot(id)` | 每 30 ms 发 `AA id` 共 100 次（与 joint_update2 的 10 ms 不同，说明时序有容差，以 `flash.py` 为准）。 |

## 9. 版本比较

`studio.py::compare_version(v1, v2)` (342-352) 按 `.` 切分逐段比较，返回 -1/0/1。新项目实现 `domain/version.py`：

- `Version.parse(raw)` 保留 `raw`，解析 `major/minor/patch`；非 `\d+\.\d+\.\d+` 即 `VersionParseError`（旧代码 `robot_test_cmd.py:8` 用的 `distutils.StrictVersion` 在 3.12 已移除，**不要移植**）。
- `same_major(a, b)` → 跨 major 阻断。
- `is_target(current, target)` → 相等即 SKIPPED。

## 10. 重启与复检

旧代码 `reboot()` (firmware.py:428-447)：`sudo reboot`，无论结果都置 `reboot_result=True`，然后断开 SDK。**没有等待、没有重连、没有复检**。新项目 `RebootService`：

1. 下发 `sudo reboot`（连接随即断开属正常）。
2. 轮询：TCP 22 可达 → SSH 可执行 `true` → 18333（Studio ws）可达 → SDK `connect()` 成功，总时限 `reboot_wait_s`。
3. 复检六类版本（§3 的读取方式）。
4. 任一启用模块不等于目标 → `FAILED`；期间 Studio 备份目录 `software-bak` 在此之后才清理。

**移植结果（2026-12-03）**：

- `application/reboot_service.py`：`reboot_once_and_wait()` 返回 `RebootOutcome`，不重试重启，命令退出码不参与判断，只在命令下发前检查取消。
- `infrastructure/network/reconnect.py`：有序轮询骨架 + `tcp_port_open()`；SSH/18333/SDK 探测由 Phase 2 会话注入。
- 第 2、3、4 步的实机执行仍未实现（属 Phase 2/5）；当前只有第 1 步与通用轮询框架。

## 11. 配置与日志

- 配置：`common/config/parse.py` 支持 ini/json、命令行 `--Section__key=value` 覆盖、`chardet` 探编码；未知键**静默忽略**；`json.load(f, encoding=)` 在 3.9+ 报错（299）。新项目用 `configparser` + 显式 schema 校验，未知键报 `ConfigurationError`。
- 日志：`log/log.py` 单例 + `RotatingFileHandler`，import 时就创建目录并打开文件，依赖 `GLOBAL.Config.execute_dir`；自定义 `SUCCESS` 级别。新项目按 CONFIGURATION/DEVELOPMENT 规范重写，格式 `[时间] [级别] [IP] [模块] 内容`，批次汇总 + 按 IP 明细两个 handler。
- 旧项目要求 Python ≤ 3.9（`collections.Iterable`、`distutils`）。新项目 3.10+，以上兼容代码一律不移植。

## 12. 移植检查清单

- [x] 已获取 `arm_tool.tar.gz`，通读 `flash.py`，确认串口节点、驱动切换命令、Boot ID 规则、YMODEM 参数；记录见 `docs/protocol-confirmation.md`。
- [x] 已从 `xarm_new_product_tool` 复核新增阻塞项：`.ko` 无部署步骤、失败无恢复、串口/SSH 无超时、板号 8 不在现行范围、全未选仍重启；结论见 `docs/protocol-confirmation.md §8.1`。
- [x] 实机确认 DG1000 `.ko` 预置路径存在且 `vermagic` 与内核一致；归档内 `.ko` 与实机内核不一致，禁止部署。见 `docs/protocol-confirmation.md §8.2`。
- [x] 已核对已安装生产工具、生产资源目录与生产 `resources.zip` 内 `arm_tool.tar.gz` 的 SHA256，与本仓库样本一致。见 `docs/protocol-confirmation.md §8.3`。
- [ ] 实机采样 DG1000：`xarm.version_number`、`get_servo_version(8)`、`get_tgpio_version()`、`arm.get_power_board_version()`、`xarm.sn`、`xarm.control_box_sn`、`xarm.axis`、`xarm.device_type`（`uname -m` 已确认 `aarch64`；其余待采样）。
- [x] 移植代码中无 `GLOBAL`、`gen.coroutine`、`yield upload`、`report_que`、硬编码密码、`known_hosts` 删除（2026-12-03 对 `upgrades/drivers/` 与 `upgrades/studio/` 复查通过）。
- [x] `install_offline` 回滚逗号、`_exec_cmds` 返回值、`json.loads(encoding=)`、`_check_size` 大小比对已修（2026-12-03，见 `upgrades/studio/installer.py` 与 `tests/unit/test_studio_installer.py`）。
- [x] 驱动包选择去掉"取最高版本"与"按 SN 猜 major"，改为精确版本唯一匹配 + 版本不可读即阻断（2026-12-03，见 `upgrades/drivers/package_rules.py` 与 `tests/unit/test_driver_package_rules.py`）。
- [x] 所有远程命令带超时；脚本经 SFTP 上传而非 `echo`（2026-12-03 AST 扫描全部 `execute_command`/`upload_file`/`execute`/`upload` 调用点均带 `timeout_s`；Studio 与固件安装脚本均经 `upload_file` 上传）。
- [x] 单元测试覆盖：SN/轴数映射、版本解析、包唯一匹配、固定顺序、退出码（`tests/unit/test_identity.py`、`test_version.py`、`test_package_rules.py`、`test_driver_package_rules.py`、`test_ordering.py`、`test_exit_codes.py`）。
- [x] 旧项目已知缺陷的静态守卫：`tests/unit/test_legacy_defect_regressions.py` 用 AST 扫描把回滚逗号、`json.loads(encoding=)`、无超时、`GLOBAL`/`gen.coroutine`/`report_que`/`distutils`、`known_hosts` 删除、硬编码密码、`echo` 写脚本固化为可执行断言（2026-12-03）。守卫有效性已用 5 类注入实验验证。
