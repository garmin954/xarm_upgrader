# MODULES.md — 模块职责与接口

## 1. 通用升级器接口

同步接口（Phase 3 更新）：

```python
class BaseUpgrader(ABC):
    item: UpgradeItemType

    def install(
        self,
        device: DeviceSession,
        context: UpgradeContext,
        package: Package,
    ) -> InstallReport:
        ...
```

具体实现使用 ABC。升级器不负责批次循环、设备重启和最终汇总。

**接口演进说明**：初版签名是 `install(context, package)`，不带设备会话——当时
还没有任何连接实现。Phase 2.5 补上真实会话后该签名无法执行远端操作，编排层
只能绕过接口直接调用安装器。现已改为接收 `DeviceSession`。

同时**移除**了初版的 `read_current_version()` 与 `resolve_package()`：版本读取
与选包由 `PreflightService.build_plan()` 统一完成，升级器再读一遍会产生两个
版本来源。升级器只做安装，不做判定。

## 2. 模块职责

> v1.1：以下"已核实"内容来自 `xarm_new_product_tool` 生产工具，行号见 `REUSE_MAP.md`。

### Firmware

- 包名：`xarmcontroller-{architecture}-{version}.tar.gz`；旧工具用正则 `xarmcontroller-{x86_64|aarch64}-\d+\.\d+\.\d+\.tar\.gz` 校验（`robot_test_cmd.py:64-65`）。
- 当前版本：**`'.'.join(map(str, xarm.version_number))`**（`robot_test_cmd.py:216`）。需求文档写的 `get_version()` 返回 `axis,type,sn,control_box_sn,version` 复合串，不能作为版本号；修正说明见 `REQUIREMENTS_CORRECTIONS.md`。
- 包内校验：tar 须含 `xarmcontroller/version.txt` 及 `xarmcontroller/xarm{axis}-type{type}-controller` 或 `xarmcontroller/xarm{axis}-controller`（`robot_test_cmd.py:72-86`）。
- 上传为 `/home/uf/xArm/tmp-xArmController`，执行 `install_firmware.sh <pkg> /home/uf/xArm <axis> <device_type>`；脚本逻辑见 `firmware.py:66-153`。
- `axis`/`device_type` 必须来自设备实时读取，不得回退到配置默认值。
- x86 平台改写 `/etc/local.d/gentoo_init.start`（`firmware.py:24-57, 350-363`）；初版 DG1000 为 ARM，不涉及。
- 版本最终确认在控制器重启后完成。

### Studio

- 包名：`xarmstudio-{architecture}-{version}.tar.gz`。
- 当前版本：通过 Studio WebSocket（`ws://<ip>:18333/ws`）发送 `get_studio_info`，读取响应 `data.version`（`xarm-studio-server/command/info_cmd.py:99-120`）。该值是 `xarm-studio-server/common/version.py::__version__`，打包进 `xarmcore` 二进制，**不是**配置文件字段。
- 旧项目 `get_studio_version()`（`remote_cmd.py:150-156`）通过 SSH 读 `xarm_config.json['version']`，但当前固件该顶层字段不存在，且 `json.loads(..., encoding=...)` 在 Python 3.9+ 报错，**不移植**。
- 安装脚本参数 `install_studio.sh <pkg> /home/uf/.UFACTORY/xarm`，两层 `tar -xhf` 解到 `/tmp/linux`，逐项 `mv`（`remote_cmd.py:38-113`）。
- 备份：`mv software software-bak`；校验 4 个关键文件（`python/bin/python`、`xarmcore/xarmcore`、`xarmdaemon/xarmdaemon`、`xarmjedi/xarm_jedi.py`）存在且大小等于包内大小；失败回滚。
- 离线安装**不会**更新 `release_config.json`。该文件只影响 `get_studio_info` 的组件版本字段（`xArmCoreVersion`、`xArmJediVersion`、`xArmDaemonVersion`、`xArmPythonSDKVersion`）；文件缺失或 JSON 损坏时，`xarm-studio-server` 回退到 `default_release_config`。Studio 主版本 `data.version` 不依赖该文件。新项目安装后仍写回顶层 `version` 以保持组件元数据一致，但写回失败只记 `warning`。
- 2026-12-09 实机只读核对（`192.168.1.76`）：`xarm_config.json` 无顶层 `version`、`xArmStudio.version=''`；`release_config.json` JSON 在第 69 行损坏且旧清单为 `2.0.2`；WS `get_studio_info` 返回 `2.8.2`。
- 备份 `software-bak` 必须在重启复检通过后清理。安装前检测到上一轮
  遗留备份时只记 WARNING，不阻断，也不自动删除或改名。
- x86 平台改写 `/etc/local.d/xarmdaemon.start`（`remote_cmd.py:22-36`）；初版不涉及。

### Servo

- 包名模式：`ServoGD32F4*_V{version}_*.bin`；目录 `driver/servo/xarm1305/`。
- 当前版本：`ret, versions = xarm.get_servo_version(8)`，返回长度 8 的列表，缺失轴为 `'*.*.*'`；实际轴数取 `xarm.axis`（`robot_test_cmd.py:361-372`）。
- 板号 1-7，逐轴烧写；远端文件名 `uf_servo_app.bin`。
- 机械臂必须断使能；`ControllerFlashTool` 在上传任何文件前读取 SDK rich
  上报的 `motor_enable_states`（0=断使能，1=使能）。任一轴使能、为 `-1`
  （上报未到）或读取失败都拒绝烧写（`DEVICE_NOT_DISABLED` /
  `DEVICE_READ_FAILED`）。该门禁**只对 Servo（板号 1-7）生效**；末端
  （9）、安全（10）、电源（11）板不要求断使能。2026-12-04 真机确认：
  仍使能时烧写返回 `ALL_SUCCEED_FLAG:F`。断使能必须是**可读状态**
  （state 0，在控制器/Studio 中 motion enable off）；急停 state 4 会让
  `get_servo_version` 返回 code 10，预检无法读取版本。
- 版本从文件名 `split('_')[1][1:]` 提取。
- 模块为 `READY` 时烧写全部轴 1..N，不做同版本跳过；全部轴都等于目标
  版本时由预检判为 `SKIPPED`，不进入安装阶段。

### End IO

- 包名模式：`xArmEndIOApp_V{version}_*.bin`；目录 `driver/end_io/xarm1305/`。
- 当前版本：`ret, v = xarm.get_tgpio_version()`，str（`robot_test_cmd.py:391`）。
- 板编号 9；远端文件名 `io_board_app.bin`；其版本字串同时作为 `flash.py` 第 5 参传入。
- 旧版 V1.x Boot ID 为 1，新版为 9；现有工具对 id ≥ 9 统一用引导 ID 1，判定规则待实机确认（见 DRIVER_FLASH §0）。

### Safe

- 包名模式：`xArmSafeApp_V{version}_*.bin`；目录 `driver/safe/mini_controller/`。
- 当前版本：**`ret, v = xarm.arm.get_power_board_version()`，取 `v[3:]`** 转 `'.'` 连接（`robot_test_cmd.py:432,482`）。需求文档写"取 `get_tgpio_version()` 后三段"，与现有代码不符；修正说明见 `REQUIREMENTS_CORRECTIONS.md`。
- 板编号 10；远端文件名 `safe_board_app.bin`。

### PWR

- 包名模式：`xArmPwrApp_V{version}_*.bin`；目录 `driver/power/mini_controller/`。
- 当前版本：同上，取 `v[:3]`（`robot_test_cmd.py:449`）。
- 板编号 11；远端文件名 `pwr_control_app.bin`。

**Safe/PWR 次版本配对（平台提示，2026-12-07）**：两块板属于同一电源管理
固件族，平台建议保持**次版本相同**（`major.minor` 一致）；版本差距过大可能
不兼容。H20 中 PWR 单独降到 `5.5.4`（Safe 为 `5.6.14`，次版本 5 vs 6）后
控制器进入 not ready，根因仍待平台/硬件最终确认。预检在本次运行涉及
Safe/PWR 至少一项时，比较**升级后的生效版本**（`READY` 取目标、`SKIPPED`
或未启用取当前版本），`major.minor` 不一致只写计划 `warnings`，**不阻断**；
平台确认后再决定是否升级为门禁。

## 3. 版本策略

- 当前版本等于目标版本：模块 `SKIPPED`，视为正常结果。
- 当前版本不等于目标版本：按配置目标版本安装，允许升级或降级。
- 严禁跨 major：第一段版本号不相等时阻断。
- major 解析前必须规范化并验证版本格式；对 `v5.0.1`、预发布后缀、SDK 元组或特殊格式，应以真实返回样本建立解析器测试。
- 解析失败时阻断，不得将无法解析的版本默认为兼容。

## 4. 设备与 SDK 适配器

`DeviceSession` 对 Application 提供：
- `connect()` / `close()`
- `read_identity()`
- `read_architecture()`
- `read_versions()`
- `upload_file()`
- `execute_command()`
- `reboot()`
- `acquire_upgrade_lock()` / `release_upgrade_lock()`

SDK 返回值应在适配层转换为领域模型。业务层不得依赖 SDK 原始 tuple/dict 结构。

`read_architecture()` 建议实现为 SSH `uname -m`（`aarch64` → 包名 `aarch64`，`x86_64` → 包名 `x86_64`），并与 TCP 18330 端口探测（有响应 = ARM，`ssh.py:85-109`）交叉校验；两者不一致即阻断。每台设备独立创建 `XArmAPI(ip)` 实例并显式 `connect()`，不复用旧项目的全局单例。

## 5. 安装报告

每个模块返回 `InstallReport`：
- 模块标识
- 开始/结束时间、耗时
- 包路径、包 SHA256
- 执行步骤及退出码
- 安装前版本（可读取时）；安装后版本由重启复检读取
- 是否要求整机重启后验证
- 失败步骤、错误码和可读原因

## 6. 事项状态（v1.1 更新）

| # | 事项 | 状态 | 依据 / 下一步 |
|---|---|---|---|
| 1 | 末端/安全/电源版本读取方式 | **已核实，已形成回写文档** | 末端 `get_tgpio_version()`；安全/电源 `arm.get_power_board_version()` 前三/后三位。需求文档写法有误，修正说明见 `REQUIREMENTS_CORRECTIONS.md`，待需求方确认。 |
| 2 | Servo 多轴版本读取方式及轴数识别 | **已核实，需区分失败值** | `get_servo_version(8)` 在 `8 > axis` 时返回全部轴列表，`xarm.axis` 为轴数。`'*.*.*'` **不只表示“无该轴”**：2026-12-02 实测急停/关节 `status=3` 时也返回 code 10 + `'*.*.*'`。新项目必须同时检查 `ret == 0` 和值可解析，不能把 `'*.*.*'` 当作“无此轴”。 |
| 3 | 架构字段取值与包名对应 | **部分核实** | 包名用 `aarch64` / `x86_64`；DG1000 = aarch64。探测方式建议 `uname -m`，旧工具用 18330 端口探测。 |
| 4 | Studio 版本来源 | **已核实（2026-12-09，源码 + 实机）** | `get_studio_info` 的 `data.version` 来自 `xarm-studio-server/common/version.py::__version__`，打包进 `xarmcore`；`release_config.json` 只提供 `xArmCoreVersion` 等组件版本。SSH 读 `xarm_config.json` 的旧路径已废弃。 |
| 5 | 固件/Studio 安装脚本参数、退出码 | **已核实** | 见 §2；回滚脚本已知缺陷（缺逗号）必须在移植时修复。 |
| 6 | 控制器端烧写工具运行方式 | **代码已核实，待实机** | 已获取 `tools/arm_tool.tar.gz` 并通读；`flash.py {axis} {id} {0\|1} {600} {io_version}` 中第 1/3/4 参在单板路径未使用。见 `docs/protocol-confirmation.md`。 |
| 7 | XS1305 + DG1000 下 `xarm.device_type` 真实取值 | **已确认（XS1305 实机）** | 影响固件包内控制器二进制名 `xarm{axis}-type{type}-controller`。2026-12-04 XS1305 实机（SN `XS130510D43A04`）`axis=7`、`device_type=7`；2026-12-02 XS1303 的样本不再作为 XS1305 依据。 |
| 8 | `XF/XI/XS1305` 轴数映射 | **已核实（SDK 源码）** | SDK `xarm/x3/xarm.py:1840` 定义 `axis_map={5:'F',6:'I',7:'S'}`，`:1844` 要求标准 xArm SN 为 `X`+F/I/S。结论：XF1305=5、XI1305=6、XS1305=7；`1305` 为系列代号。旧代码同规则，但其 `sn[1]=='X'→6` 分支不移植。2026-12-02 XS1303 实测 `XS`+`axis=7` 一致。2026-12-07 实机以 `XI1305`/6 轴出现（SN `XI130504F56A13`）；2026-12-10 客户确认 XF/XI/XS 1305 + DG1000 正式支持。运行时以 `xarm.axis` 为准并交叉校验。 |
| 9 | 末端板 Boot ID 判定规则 | **判定依据已核实；Boot 进入待实机** | `io_version[0] == '1'` → `AA 01`，否则 `AA 09`；安全 10→`AA 0A`，电源/基板 11/12→`AA 01`（`joint_update2.py:167`）。生产版本基线证明 1.x=旧 tgpio、2.x/3.x=新版（`config.py:77-80`）。旧代码用首字符判断，`'*.*.*'` 会误选 9、`10.x` 会误判 1；新项目必须解析 major，1→1、2/3→9，其余阻断。Boot 进入行为仍需实机验证。见 `protocol-confirmation.md §5.2`。 |
| 10 | 串口节点映射（ARM） | **代码已核实，待实机** | 9→`ttyAMA2`，10→`ttyAMA3`，11→`ttyAMA4`，其余（1-8、12）→`ttyAMA1`；构造参数 `ttyAMA4` 未用于单板路径。 |
| 11 | `amba-pl011_official.ko` 部署 | **已确认预置（实机只读）** | DG1000 `uname -r=5.10.110-rt65-v8-v1.0.2+`，目标路径存在，44,000 bytes，SHA256 `dad86ba2...`，`vermagic` 与内核完全一致；生产 `decompression_flash_tool()` 只解压，依赖镜像预置。归档内 `.ko` 的 `vermagic=5.10.92-rt60-v8-v1.0.1+`，**不可部署**。 |
| 12 | 烧写失败后的驱动/服务恢复 | **初版按生产逻辑处理（2026-12-02）** | `flash.py` 烧写后不恢复 `amba-pl011`、不重启被 kill 的 `xArmX3-controler` / `UserProgramServer`；`rmmod`/`insmod` 返回码由 `os.popen()` 丢弃，未检查；生产 wrapper 仅在全部成功时 `reboot()`，失败返回 `-10`（`firmware.py:922-926`）。**初版照此执行：失败停止当前设备，不恢复、不自动重启、不重试，现场由人工处理或整机重启。** 平台人工恢复文档仍待补，但不阻塞初版实现。见 `DRIVER_FLASH.md §9.1`。 |
| 13 | 板号 8 / FT 是否在范围 | **不在现行生产范围** | 现行生产工具没有 `ft_bin_file` 参数、不上传 `ft_app.bin`，`range(1, 8)` 只处理 1-7（`firmware.py:1002-1062`）；旧备份才支持 FT。若需求包含 FT，必须补包规则、上传和验收。 |
| 14 | 末端 `io_version` 读取失败 | **代码已核实，需严格校验** | SDK 读取失败通常返回 `'*.*.*'` 而非空串；生产自动选包路径检查 `io_ret`，但烧写调用忽略 `io_ret`。新项目必须要求 `ret == 0` 且版本可解析，不能用 `*.*.*` 猜 Boot ID。 |
| 15 | 全模块未启用时的重启行为 | **生产缺陷，禁止移植** | 生产工具在 `servo_ids` 为空、所有模块未勾选时仍会 `all_succeed=True` 并 `reboot()`；新项目必须返回 `NO_UPGRADE_REQUIRED` 且不重启。 |
| 16 | `.ko` 加载验证 | **初版不做独立验证（2026-12-02）** | 文件存在且 `vermagic` 匹配不等于 `insmod` 成功；`flash.py` 不检查 `insmod` 返回码。生产客户端不直接加载 `.ko`，只在烧写流程内由 `flash.py` 内联切换；生产项目没有独立加载验证或失败恢复步骤。**初版按生产逻辑不增加独立加载验证门禁**，风险保留，待平台给出恢复流程后补做。加载会停止控制器服务，仍不得在未确认恢复流程时手动执行。见 `DRIVER_FLASH.md §9.1`。 |
| 17 | 跳过/无需升级的退出码 | **已确认（2026-12-02）** | 正常同版本跳过和 `NO_UPGRADE_REQUIRED` 返回退出码 `0`，不重启控制器；不设独立“跳过”退出码。失败/阻断/停止返回 `1`，配置/资源错误返回 `2`。详见 `UPGRADE_FLOW.md §7`。 |
| 18 | 烧写重试策略 | **已确认（2026-12-02）** | `flash_retry` 固定为 `0`，配置加载器和 `UpgradeContext` 均拒绝非 `0`；不移植生产 wrapper 的 5 次调用或软/硬复位重试。烧写失败立即停止当前设备，不自动重试、不恢复驱动、不整机重启。详见 `DRIVER_FLASH.md §7`。 |
| 19 | 多 IP 批次失败隔离 | **已确认（2026-12-02）** | 单台设备失败只停止该设备，关闭会话后继续下一台；下一台重新创建会话、重新识别和读取版本，不复用失败状态。批次汇总任一台失败时退出码为 `1`，但执行仍继续。Ctrl+C 例外，不启动后续 IP。详见 `UPGRADE_FLOW.md §5`。 |
| 20 | Safe/PWR 版本兼容边界 | **平台提示，根因待确认（2026-12-07）** | Safe 与 PWR 同属电源管理固件，平台建议保持次版本（`major.minor`）相同；差距过大可能不兼容。H20 PWR `5.6.11 → 5.5.4`（Safe `5.6.14`）后控制器 not ready，与次版本差异吻合。预检比较升级后生效版本的 `major.minor`，不一致只写 `warnings`、不阻断，待平台确认后再决定是否升级为门禁。 |
