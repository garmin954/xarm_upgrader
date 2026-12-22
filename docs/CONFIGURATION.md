# CONFIGURATION.md — 配置与升级包规范

## 1. 配置文件

配置文件为 INI 格式，由 `configparser` 读取，并对未知键、缺失键和非法值进行显式校验。

```ini
[common]
ip_file = ips.txt
items = firmware,studio,servo,end_io,safe,pwr
reboot_wait_s = 180
connect_timeout_s = 10
retry = 1
log_dir = log

[Paths]
package_root = packages
flash_tool_dir = tools

[Versions]
firmware_xarm = 2.8.2
studio_xarm = 2.8.2
servo_1305 = 5.0.19
end_io_1305 = 3.1.7
safe_mini = 5.6.15
pwr_mini = 5.6.11
```

`retry` 控制驱动烧写重试：单板首次失败后最多重新执行整个 `flash.py`
`retry` 次，总尝试次数为 `retry + 1`；`retry = 0` 不重试，范围 `0..4`
（`4` 对应旧生产工具最多 3 次软重启 + 2 次硬重启、共 5 次尝试）。前 3 次
尝试第 3 个参数为 `0`（软重启），第 4 次起为 `1`（硬重启）；重试是重新
执行控制器端 `flash.py`，不是客户端直接发送字符 `M`。

命令超时 `COMMAND_TIMEOUT_S` 是代码常量
（`src/xarm_upgrader/config/constants.py`），不再通过配置文件设置：
`[common]` 中出现 `command_timeout_s` 会按未知键拒绝。详见
`DRIVER_FLASH.md §7`。

Safe 与 PWR 同属电源管理固件族，平台建议 `safe_mini` 与 `pwr_mini` 保持
次版本相同（`major.minor` 一致），版本差距过大可能不兼容。每次运行涉及
Safe/PWR 至少一项、且升级后的生效版本次版本不一致时，预检会在计划
`warnings` 中提示；当前**不阻断**写操作。

### 未来机型的显式例外（预留）

正式支持组合为 `XF1305 / XI1305 / XS1305 + DG1000`，这三种机型不需要
额外配置。`allow_arm_models` 仅保留给未来新增的 1305 机型：

```ini
[common]
# 可选；默认空。只接受已在代码中识别的 1305 机型。
# 当前 XF/XI/XS 已正式支持，下面的示例只演示语法，不会改变行为。
allow_arm_models = XF1305
```

该例外只能通过配置文件开启；CLI 不提供临时开关，避免安全例外只存在于
一次性命令历史里。

- 只放宽 `ensure_upgrade_supported()` 的**机型**门禁；
- SN 格式/代际、控制器 SN/型号、架构、六类版本、包唯一
  匹配与 SHA256、跨 major 阻断、设备锁全部保留；轴数以 SDK 实时读取为准；
- 对未列入正式支持矩阵的未来机型，构建出的计划会在 `warnings` 中记录该例外；
- 默认空。新增机型仍须完成硬件验证并通过验收后才能列入正式支持矩阵。

### 受控预检 CO0（默认关闭）

当控制器未使能或处于急停 IO 错误（如 `error_code=2`）时，预检读取
servo/end_io 版本会返回 code 10。显式开启以下配置后，生产预检会：

1. 读架构；
2. 置高 CO0（可逆数字输出）；
3. 读身份并完成 SN/机型/控制器/架构校验；
4. 把 CO0 拉低再拉高，重新打开版本窗口；
5. 轮询读取本次启用模块的版本（Servo/End IO 未启用时不读取）；
6. 恢复 CO0 原值；
7. 再解析唯一包并生成计划。

```ini
[common]
# 可选；默认 false。显式开启受控预检 CO0 辅助。
preflight_co0 = true
```

该能力只能通过配置文件开启；CLI 不提供临时开关。该开关：

- **默认关闭**；不做自动探测、不做隐式开启；
- 只写 CO0 这一个可逆数字输出，不调用 `motion_enable`、`set_mode`、
  `set_state` 或任何运动接口；
- 无论成功、失败或异常，都恢复 CO0 原值；恢复失败则预检失败，不进入
  模块写阶段；
- 计划 `warnings` 会记录“preflight CO0 assist enabled”；
- 这是对 `AGENTS.md` 第 2 条“身份/版本/包校验前不得写设备”的**显式、
  受控例外**：硬件要求 CO0 在读取身份前就为高，才能在身份读取后重开
  版本窗口；预检仍在同一流程内完成全部身份、版本和包校验后才允许模块
  写操作；
- 不改变默认生产路径；未显式开启时预检仍只读，servo/end_io 不可读即阻断。

SSH 凭据不写入 INI。配置只保留端口与用户名：

```ini
[ssh]
port = 22
username = uf
```

主机密钥策略：与旧生产工具一致，正式连接会自动接受 `known_hosts` 中尚不存在
的控制器主机密钥，因此无需为每台控制器手工执行 `ssh-keyscan`；若
`~/.ssh/known_hosts` 已有同一 IP 且密钥不匹配，连接仍会被拒绝。工具不会删除
或改写用户的 `known_hosts` 文件。

### SSH 密码策略

两代固件的 SSH 密码固定在 `src/xarm_upgrader/infrastructure/ssh/credentials.py`，
**不读取环境变量**：

| 场景 | 判定依据 | 密码来源 |
|---|---|---|
| 新固件 | 18330 端口发送 `UFACTORY` 后返回非空 | `NEW_FIRMWARE_PASSWORD` |
| 出厂默认 / 老固件 | 18330 无响应或连接失败 | `LEGACY_FIRMWARE_PASSWORD` |

说明与边界：

- 密码只允许出现在 `credentials.py`；其它生产源码出现密码字面量时测试会失败。
- 配置加载器仍拒绝 `password` / `secret` / `token` 等键，密码不会混进
  会被分发或提交的配置文件。
- 传输层、异常、日志与 `repr(session)` 继续脱敏。
- 若仓库需要对外分发，应先轮换这两组密码，而不是直接发布源码。


## 2. IP 输入

- 默认读取 `ips.txt`。
- `--ip` 指定单台设备。
- `--ip-file` 指定 IP 文件。
- 同时提供时 `--ip` 优先。
- 去重但保留首次出现顺序。
- 对非法 IP 在执行前报配置错误，不得静默跳过。

## 3. 包目录

```text
packages/
├── firmware/
│   └── xarmcontroller-{architecture}-{version}.tar.gz
├── studio/
│   └── xarmstudio-{architecture}-{version}.tar.gz
└── driver/
    ├── servo/xarm1305/ServoGD32F4*_V{version}_*.bin
    ├── end_io/xarm1305/xArmEndIOApp_V{version}_*.bin
    ├── safe/mini_controller/xArmSafeApp_V{version}_*.bin
    └── power/mini_controller/xArmPwrApp_V{version}_*.bin

tools/
├── arm_tool.tar.gz   # aarch64 控制器
└── x86_tool.tar.gz   # x86_64 控制器
```

文件名模式用于候选筛选，不足以证明包内容正确。必须结合 manifest 或包内元数据检查机型、架构、模块和版本。

## 4. PackageValidator

输入：模块、目标版本、设备型号、控制器架构、包根目录。

规则：
- 仅匹配精确目标版本和兼容设备。
- 零个候选包：`PackageResolutionError`。
- 多个候选包：`PackageResolutionError`，要求人工消除歧义。
- 包类型、扩展名、文件大小、可读性必须检查。
- 不允许自动选择“最新”或按目录顺序选择。

## 5. Manifest 建议

```json
{
  "schema_version": 1,
  "module": "servo",
  "version": "5.0.19",
  "models": ["XS1305"],
  "controller_models": ["DG1000"],
  "architectures": ["aarch64", "x86_64"],
  "filename": "ServoGD32F425App_V5.0.19_example.bin",
  "sha256": "..."
}
```

Manifest 字段必须与实际发布包格式协商确定。SHA256 可检测传输或存储损坏，但不能单独证明发布者身份；如需防篡改，应引入签名和可信密钥发布流程。

## 6. 安全解包

- 先列出归档成员。
- 拒绝绝对路径、`..` 路径穿越、危险符号链接和目标目录外写入。
- 在临时目录解包，校验完成后再原子替换。
- 保留旧版本备份，成功复检后再清理；Studio 例外：安装成功后立即重启服务并
  核对目标版本，版本一致时清理 `software-bak`，版本不一致或启动失败时保留。
- 解包失败不得破坏现有可运行目录。

## 7. 配置校验

- `items` 只允许六个已知模块名。
- `reboot_wait_s`、超时、重试次数必须在合理范围内。
- 目标版本必须非空且可解析。
- 路径相对项目根目录解析；禁止路径逃逸。
- 启用模块缺少目标版本或升级包时，批次开始前报错。
