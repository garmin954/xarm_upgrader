# MODULES.md — 模块职责与接口

## 1. 通用升级器接口

同步接口：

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

升级器只负责安装，不负责批次循环、设备重启、最终汇总、版本读取或选包。
版本读取与选包由 `PreflightService.build_plan()` 统一完成，避免出现两个
版本来源。

## 2. 模块职责

### 驱动模块通用行为

Servo / End IO / Safe / PWR 统一通过 `ControllerFlashTool` 调用控制器端
`flash.py`。单块板烧写失败后按 `common.retry` 重新执行整个 `flash.py`
（`retry = N` 表示首次失败后最多再试 N 次，总尝试次数 N+1；前 3 次尝试
软重启参数 `0`，第 4 次起硬重启参数 `1`），不显式发送字符 `M` 重试；
重试耗尽仍失败则停止当前设备后续板卡，不自动恢复、不自动重启控制器。

### Firmware

- 包名：`xarmcontroller-{architecture}-{version}.tar.gz`。
- 当前版本：`'.'.join(map(str, xarm.version_number))`。不能把 `get_version()`
  返回的 `axis,type,sn,control_box_sn,version` 复合串当作版本号。
- 包内校验：tar 须含 `xarmcontroller/version.txt` 及
  `xarmcontroller/xarm{axis}-type{type}-controller` 或
  `xarmcontroller/xarm{axis}-controller`。
- 上传为 `/home/uf/xArm/tmp-xArmController`，执行
  `install_firmware.sh <pkg> /home/uf/xArm <axis> <device_type>`。
- `axis`/`device_type` 必须来自设备实时读取，不得回退到配置默认值。
- 支持 `aarch64` 与 `x86_64` 的 DG1000 控制器：
  - 固件包按设备架构选择 `xarmcontroller-aarch64-*` 或 `xarmcontroller-x86_64-*`；
  - `x86_64` 安装成功后额外写入 `/etc/local.d/gentoo_init.start`（启动参数
    `loutesc`，属主 `root:root`，权限 `0744`）；脚本经 SFTP 上传到临时路径
    再移动，写入失败则本次安装失败。
- 版本最终确认在控制器重启后完成。

### Studio

- 包名：`xarmstudio-{architecture}-{version}.tar.gz`。
- 当前版本：通过 Studio WebSocket（`ws://<ip>:18333/ws`）发送
  `get_studio_info`，读取响应 `data.version`。该值来自 Studio 服务端程序，
  **不是**配置文件字段；不能通过 `xarm_config.json` 读取。
- 安装脚本参数 `install_studio.sh <pkg> /home/uf/.UFACTORY/xarm`，两层
  `tar -xhf` 解到 `/tmp/linux`，逐项 `mv`。安装脚本使用独立超时
  `STUDIO_INSTALL_TIMEOUT_S = 180s`，不沿用通用 60s 命令超时；现场 SD 卡
  解压、删除旧 `software` 与搬迁文件实测可接近或超过 60s。
- 备份：`mv software software-bak`；校验 4 个关键文件
  （`python/bin/python`、`xarmcore/xarmcore`、`xarmdaemon/xarmdaemon`、
  `xarmjedi/xarm_jedi.py`）存在且大小等于包内大小；失败回滚。
- 离线安装**不会**更新 `release_config.json`。该文件只影响
  `get_studio_info` 的组件版本字段；文件缺失或 JSON 损坏时，Studio 服务端
  回退到 `default_release_config`，Studio 主版本 `data.version` 不依赖该
  文件。安装后仍写回顶层 `version` 以保持组件元数据一致，写回失败只记
  `warning`。
- 备份 `software-bak` 在安装成功后**立即**清理：安装器先停止并重启 Studio
  服务，通过 WebSocket 读取版本与目标版本比较；版本一致才删除
  `software-bak` 并继续后续模块，版本不一致停止当前设备流程并保留备份，
  启动失败（含启动脚本缺失、停止未确认、启动命令失败、等待/读取超时）只记
  warning 并继续后续流程，不清理备份。清理失败只记 warning，最终整机重启复检
  通过后的 `after_verification()` 仍会幂等重试。上传的安装脚本和包由
  `_cleanup_remote_artifacts` 立即清理，`/tmp/linux` 由安装脚本自行清理。
- 备份前固定按旧生产工具顺序执行 `chown -R uf:uf software` →
  `rm -rf software-bak` → `mv software software-bak`，不做残留检测或条件
  删除。安装成功后版本校验通过时立即清理本轮 `software-bak`；启动失败、
  版本不一致或安装失败时本轮备份继续保留。
- 支持 `aarch64` 与 `x86_64` 的 DG1000 控制器；Studio 包按设备架构选择
  `xarmstudio-aarch64-*` 或 `xarmstudio-x86_64-*`。
- `x86_64` 安装成功后额外写入 `/etc/local.d/xarmdaemon.start`（属主
  `root:root`，权限 `0744`）；脚本经 SFTP 上传到临时路径再移动，写入失败
  触发 Studio 回滚并记失败。固件与 Studio 共用
  `upgrades/boot_script.py::deploy_boot_script` 完成同样部署与失败清理。
- Studio 服务进程的停止、启动、版本恢复轮询与稳定结果状态集中在
  `upgrades/studio/service.py::StudioService`；安装事务在安装前调用 `stop()`，
  安装成功后通过 `restart(expected_version=...)` 重启服务并按目标版本校验。
  版本不一致使用 `STUDIO_UPDATE_VERIFICATION_FAILED`，启动类失败只记 warning。
  重启结果携带 `succeeded`、`failure_step`、`error_code` 与 `reason`，不重启
  控制器；诊断脚本默认以未指定目标版本的方式校验重启前后版本一致，也可用
  `--start-only` 调用 `start()` 仅启动 Studio 服务进程并核验版本可读，不停止
  现有进程、不比较版本、不处理安装包或备份。预检与安装
  共用 `validate_package_version()` 校验包内版本。

### Servo

- 包名模式：`ServoGD32F4*_V{version}_*.bin`；目录 `driver/servo/xarm1305/`。
- 当前版本：`ret, versions = xarm.get_servo_version(8)`，返回长度 8 的列表，
  缺失轴为 `'*.*.*'`；实际轴数取 `xarm.axis`。必须同时检查 `ret == 0` 和
  值可解析，不能把 `'*.*.*'` 当作“无此轴”。
- 板号 1-7，逐轴烧写；远端文件名 `uf_servo_app.bin`。
- 机械臂必须断使能；`ControllerFlashTool` 在上传任何文件前读取 SDK rich
  上报的 `motor_enable_states`（0=断使能，1=使能）。任一轴使能、为 `-1`
  （上报未到）或读取失败都拒绝烧写（`DEVICE_NOT_DISABLED` /
  `DEVICE_READ_FAILED`）。该门禁**只对 Servo（板号 1-7）生效**；末端
  （9）、安全（10）、电源（11）板不要求断使能。仍使能时烧写会返回
  `ALL_SUCCEED_FLAG:F`。停止状态和断使能不会影响读取关节版本；若
  `get_servo_version` 返回 code 10，表示控制器返回错误，应检查控制器错误
  状态（`error_code` / `warn_code`）并排除控制器错误后重试。
- 版本从文件名 `split('_')[1][1:]` 提取。
- 模块为 `READY` 时烧写全部轴 1..N，不做同版本跳过；全部轴都等于目标
  版本时由预检判为 `SKIPPED`，不进入安装阶段。

### End IO

- 包名模式：`xArmEndIOApp_V{version}_*.bin`；目录
  `driver/end_io/xarm1305/`。
- 当前版本：`ret, v = xarm.get_tgpio_version()`，str；读取失败通常返回
  `'*.*.*'`，必须要求 `ret == 0` 且版本可解析。
- 板编号 9；远端文件名 `io_board_app.bin`；其版本字串同时作为 `flash.py`
  第 5 参传入。
- Boot ID 按末端版本 major 判断：1.x → 1，2.x/3.x → 9，其它值阻断；
  不能只看首字符（`10.x` 会误判为 1，`*.*.*` 会误判为 9）。

### Safe

- 包名模式：`xArmSafeApp_V{version}_*.bin`；目录
  `driver/safe/mini_controller/`。
- 当前版本：`ret, v = xarm.arm.get_power_board_version()`，取 `v[3:]`
  转 `'.'` 连接。
- 板编号 10；远端文件名 `safe_board_app.bin`。

### PWR

- 包名模式：`xArmPwrApp_V{version}_*.bin`；目录
  `driver/power/mini_controller/`。
- 当前版本：同上，取 `v[:3]`。
- 板编号 11；远端文件名 `pwr_control_app.bin`。

**Safe/PWR 次版本配对**：两块板属于同一电源管理固件族，平台建议保持
**次版本相同**（`major.minor` 一致）；版本差距过大可能不兼容。预检在本次
运行涉及 Safe/PWR 至少一项时，比较**升级后的生效版本**（`READY` 取目标、
`SKIPPED` 或未启用取当前版本），`major.minor` 不一致只写计划 `warnings`，
**不阻断**。

## 3. 版本策略

- 当前版本等于目标版本：模块 `SKIPPED`，视为正常结果。
- 当前版本不等于目标版本：按配置目标版本安装，允许升级或降级。
- 严禁跨 major：第一段版本号不相等时阻断。
- major 解析前必须规范化并验证版本格式；对 `v5.0.1`、预发布后缀、SDK
  元组或特殊格式，应以真实返回样本建立解析器测试。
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

SDK 返回值应在适配层转换为领域模型。业务层不得依赖 SDK 原始 tuple/dict
结构。

`read_architecture()` 通过 SSH `uname -m` 读取（`aarch64` → 包名
`aarch64`，`x86_64` → 包名 `x86_64`），并与 TCP 18330 端口探测（有响应 =
ARM）交叉校验；两者不一致即阻断。每台设备独立创建 `XArmAPI(ip)` 实例并
显式 `connect()`。

## 5. 安装报告

每个模块返回 `InstallReport`：

- 模块标识
- 开始/结束时间、耗时
- 包路径、包 SHA256
- 执行步骤及退出码
- 安装前版本（可读取时）；安装后版本由重启复检读取
- 是否要求整机重启后验证
- 失败步骤、错误码和可读原因
