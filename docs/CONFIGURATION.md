# CONFIGURATION.md — 配置与升级包规范

## 1. 配置文件

建议使用 `configparser` 读取 INI，并对未知键、缺失键和非法值进行显式校验。

```ini
[common]
ip_file = ips.txt
items = firmware,studio,servo,end_io,safe,pwr
reboot_wait_s = 180
connect_timeout_s = 10
command_timeout_s = 60
retry = 1
flash_retry = 0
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

`retry` 仅用于连接、查询和经确认可安全重试的非破坏性操作。驱动烧写由 `flash_retry` 单独控制，**初版固定为 `0`，加载器对任何非 `0` 值直接报 `ConfigurationError`**；该值不受 `retry` 影响，也不存在软复位/硬复位重试模式。详见 `DRIVER_FLASH.md §7`。

SSH 凭据不写入 INI。建议增加：

```ini
[ssh]
port = 22
username = uf
password_env = XARM_SSH_PASSWORD
password_env_legacy = XARM_SSH_PASSWORD_LEGACY
```

不同固件代际的控制器 SSH 密码不同，因此需要两个环境变量：

| 场景 | 判定依据 | 使用变量 |
|---|---|---|
| 新固件 | 18330 端口发送 `UFACTORY` 后返回非空 | `password_env` |
| 出厂默认 / 老固件 | 18330 无响应或连接失败 | `password_env_legacy` |

- 配置里只出现**环境变量名**，密码值由操作员在 shell 环境中设置。
- 运行时只读探测 18330 决定使用哪一套，探测不发送密码、不做认证。
- 缺少对应变量时报 `ConfigurationError`，消息只含变量名，不含任何密码内容。
- 两个变量名必须不同，否则加载器报错。
- 旧项目 `ssh.py:121` 的硬编码密码不得复制进代码、配置或文档。

密码从环境变量读取（或 `getpass` 交互输入），缺失时报 `ConfigurationError`；日志与异常中一律脱敏。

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
└── arm_tool.tar.gz
```

文件名模式用于候选筛选，不足以证明包内容正确。必须结合 manifest 或包内元数据检查机型、架构、模块和版本。

## 4. PackageResolver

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
  "architectures": ["aarch64"],
  "filename": "ServoGD32F425App_V5.0.19_example.bin",
  "sha256": "..."
}
```

Manifest 字段必须与实际发布包格式协商确定。SHA256 可检测传输或存储损坏，但不能单独证明发布者身份；如需防篡改，应引入签名和可信密钥发布流程。

## 6. 安全解包

- 先列出归档成员。
- 拒绝绝对路径、`..` 路径穿越、危险符号链接和目标目录外写入。
- 在临时目录解包，校验完成后再原子替换。
- 保留旧版本备份，成功复检后再清理。
- 解包失败不得破坏现有可运行目录。

## 7. 配置校验

- `items` 只允许六个已知模块名。
- `reboot_wait_s`、超时、重试次数必须在合理范围内。
- 目标版本必须非空且可解析。
- 路径相对项目根目录解析；禁止路径逃逸。
- 启用模块缺少目标版本或升级包时，批次开始前报错。
