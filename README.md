# xarm-upgrader

面向 xArm 控制器与驱动板的**批量串行升级工具**，提供 CLI 与 Python API。采用同步、逐台、逐模块、逐轴串行执行；任何写操作前都必须完成身份、版本、架构与升级包校验。

在线文档：https://garmin954.github.io/xarm_upgrader/

## 目录

- [正式支持范围](#正式支持范围)
- [升级前安全检查](#升级前安全检查)
- [安装](#安装)
- [快速开始](#快速开始)
- [运行行为与退出码](#运行行为与退出码)
- [作为 Python SDK 使用](#作为-python-sdk-使用)
- [只读诊断](#只读诊断)
- [文档索引](#文档索引)
- [重要限制](#重要限制)

## 正式支持范围

- **机械臂机型**：XF1305（5 轴）、XI1305（6 轴）、XS1305（7 轴）。
- **控制器**：DG1000 Mini 通用控制器，控制器 SN 必须为 `DG1000` 开头的 14 位字母/数字。
- **控制器架构**：`aarch64` 与 `x86_64`；固件包、Studio 包和驱动烧写工具均按设备架构自动选择。
- **未支持范围**：XS1303、UF850 等更早代际或未列入支持矩阵的机型不得宣称支持；新增机型须完成硬件验证并通过验收。
- **运行平台**：Windows / Linux Python 3.11–3.14 客户端（建议 3.11）；实际 SDK 平台兼容性必须在目标环境验证。
- **执行方式**：一次运行可处理一个或多个控制器 IP，严格逐台串行，不并发。

## 升级前安全检查

1. **升级关节驱动前，必须由现场操作人员确认机械臂已断使能。**
2. 保证控制器、机械臂和驱动板供电稳定；升级过程中禁止断电、拔线或重启。
3. 使用与设备型号、控制器架构、目标版本匹配的正式升级包。
4. 升级期间禁止通过其他脚本、SDK 工具或维护工具同时操作同一控制器。
5. 不要在未经硬件工程师确认的情况下中断串口 Boot / Ymodem 传输。
6. 任何包匹配、SN、major 版本、设备架构或硬件识别校验失败，工具必须阻断升级。

## 安装

### 从 GitHub 安装

已安装 Python 3.11–3.14（建议 3.11）的目标机器可直接从 GitHub 安装（真实设备操作需要 `device` 额外依赖）：

```bash
python -m pip install "xarm-upgrader[device] @ git+https://github.com/garmin954/xarm_upgrader.git@main"
```

正式使用建议固定到已发布 tag（将 `<tag>` 替换为实际版本号）：

```bash
python -m pip install "xarm-upgrader[device] @ git+https://github.com/garmin954/xarm_upgrader.git@<tag>"
```

私有仓库需先完成 GitHub 认证，或改用 SSH：

```bash
python -m pip install "xarm-upgrader[device] @ git+ssh://git@github.com/garmin954/xarm_upgrader.git@main"
```

从 GitHub 安装只包含程序本身；`packages/`、`tools/`、IP 文件与 `upgrade_config.ini` 仍需按现场环境单独准备。

### 本地开发安装

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[device]"
```

只做配置或本地资源检查时，可不安装 `device` 额外依赖：`python -m pip install -e .`。

## 快速开始

### 1. 准备配置与升级资源

```text
xarm-upgrader/
├── upgrade_config.ini   # 配置：IP 文件、启用模块、目标版本、目录
├── ips.txt              # 每行一个控制器 IP，支持空行与 # 注释
├── packages/            # 固件 / Studio / 驱动升级包
└── tools/               # arm_tool.tar.gz（aarch64）与 x86_tool.tar.gz（x86_64）
```

`packages/`、`tools/` 不纳入版本库（体积大且为厂商制品），请按 [配置与升级包规范](docs/CONFIGURATION.md) 在本地放置。配置示例见仓库中的 [`upgrade_config.ini`](upgrade_config.ini)。

### 2. 校验配置与本地资源

```bash
xarm_upgrader --check
```

`--check` 只校验配置与本地资源，不连接设备；缺失或不匹配的路径、版本和工具归档会直接报告。

### 3. 执行升级

```bash
# 升级单台设备
xarm_upgrader --ip 192.168.1.101

# 按 IP 文件顺序逐台升级
xarm_upgrader --ip-file ips.txt

# 指定配置文件
xarm_upgrader --config /path/to/upgrade_config.ini --ip 192.168.1.101
```

安装后可直接使用已注册命令 `xarm_upgrader`（`xarm-upgrader` 等价）；查看帮助：`xarm_upgrader -h`。在源码仓库中也可使用 `python upgrade.py <参数>`，参数相同。

- `--ip` 与 `--ip-file` 同时提供时，以 `--ip` 为准；未提供时读取配置中的默认 IP 文件（默认 `ips.txt`）。
- IP 文件忽略空行与 `#` 开头注释，重复 IP 去重并保留首次出现顺序。

## 运行行为与退出码

- **固定模块顺序**：Firmware → Studio → Servo → End IO → Safe → PWR；配置只控制启用与目标版本，不改变顺序。
- **预检门禁**：连接 → 架构 → 身份/SN/机型/控制器 → 版本 → 包解析；任一项失败即阻断该设备。
- **跳过规则**：当前版本等于目标版本时跳过；跨 major 升级或降级一律阻断。
- **失败隔离**：单台设备失败只停止当前设备，不自动重启该设备，也不影响后续 IP；重跑时必须重新连接、识别、读取版本并重新校验。
- **重启规则**：全部启用模块成功且至少升级了一项时，控制器最多整机重启一次；全部跳过不重启。
- **驱动烧写**：逐轴、单板串行；单板失败后按 `common.retry` 重新执行 `flash.py`（`retry = N` 表示首次失败后最多再试 N 次，总尝试次数 N+1；前 3 次软重启参数，第 4 次起硬重启参数），不自行发送字符 `M` 重试。
- **日志**：默认写入 `log_dir`（默认 `log`），每次运行生成批次汇总 `batch_<时间戳>_summary.log`，并按设备 IP 生成独立明细日志。
- **安全取消**：Ctrl+C 只设置取消标志，在下一个安全边界停止，不强行中断 Boot / Ymodem 传输。

退出码：

| 退出码 | 含义 |
|---:|---|
| `0` | 全部成功，或全部无需升级 |
| `1` | 至少一台设备失败 / 阻断 / 停止，或存在异常跳过；批次中部分失败仍返回 `1` |
| `2` | 配置或本地资源错误（连接设备前返回） |

## 作为 Python SDK 使用

在宿主项目的 Python 环境中安装（真实设备操作需要 `device` 额外依赖）：

```bash
python -m pip install "xarm-upgrader[device] @ git+https://github.com/garmin954/xarm_upgrader.git@main"
```

如果宿主使用 `pyproject.toml` 管理依赖：

```toml
[project]
dependencies = [
    "xarm-upgrader[device] @ git+https://github.com/garmin954/xarm_upgrader.git@main",
]
```

仅做配置或本地资源检查时可去掉 `[device]`；正式使用建议把 `@main` 替换为固定 tag。

最小调用：

```python
from xarm_upgrader import run_upgrade

# 返回每台设备一个 dict 的列表；不传目标时读取配置中的默认 IP 文件。
result = run_upgrade()
result = run_upgrade("upgrade_config.ini", ip="192.168.1.101")
for device in result:
    print(device["ip"], device["arm_sn"], device["arm_model"], device["state"])
```

需要完整结果对象、取消令牌或配置读写时，使用状态化门面 `XarmUpgrader`：

```python
import logging

from xarm_upgrader import UpgradeAbort, XarmUpgrader
from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.exit_codes import exit_code_for_batch, exit_code_for_error

logging.basicConfig(level=logging.INFO)

upgrader = XarmUpgrader(
    ips=["192.168.1.101"],
    config="upgrade_config.ini",
    log=None,
)
token = CancellationToken()  # 宿主的取消入口调用 token.cancel("...")

try:
    result = upgrader.run(cancellation=token)
except UpgradeAbort as exc:
    # 批次开始前的配置/资源错误；单台设备的失败记录在 result 里，不抛异常。
    raise SystemExit(int(exit_code_for_error(exc)))

for device in result.devices:
    print(device.ip, device.arm_sn, device.arm_model, device.state.value, device.error_code)
raise SystemExit(int(exit_code_for_batch(result)))
```

要点：

- **公开入口**：函数式 `run_upgrade()` 与状态化门面 `XarmUpgrader`。公开结果契约（结果类型、状态、错误码及依赖值类型）由 `xarm_upgrader.results` 拥有并从包根导出。
- **结果字段**：`run_upgrade()` 返回每台设备一个 dict 的列表；`BatchResult.to_dict()` / `to_device_dicts()` 可投影为 JSON 友好字典。设备结果包含 `arm_sn`、`arm_model`、`xarm_type`、`controller_sn`；Servo 模块包含逐轴前后版本 `current_axis_versions` / `verified_axis_versions`。
- **初始化与复用**：`XarmUpgrader(ips, config, log, ip_file)` 可复用配置、目标 IP 与日志设置。单台设备的失败不会抛异常，而是记录在 `result.devices[*].state` / `error_code`；只有批次开始前的配置、本地资源、参数类错误会抛 `UpgradeAbort`。
- **目标管理**：`upgrader.add_ip()` 向内存目标追加 IP；`upgrader.run()`、`upgrader.reboot()`、`upgrader.unlock()`、`upgrader.get_current_versions()` 不传目标时处理全部持有目标，也可传入单个或多个 IP。
- **日志与进度**：进度默认写入包 logger `xarm_upgrader`，宿主用标准 `logging` 配置接收；`log=` 支持 `logging.Logger`、`ProgressReporter`、日志目录路径或 `None`；传入 `NULL_PROGRESS_REPORTER` 可静默运行。
- **取消**：由宿主令牌驱动，只在模块边界、重启前等安全边界停止。CLI 可用 `CancellationService(token).install_sigint_handler()` 获得 Ctrl+C 即时提示。
- **无全局副作用**：导入 `xarm_upgrader` 不会修改宿主的解释器全局设置，也不会自动安装信号处理器或配置全局日志。
- **主动重启**：`upgrader.reboot()` 返回 `RebootCommandResult`；门禁、锁与等待语义与 CLI `--reboot` 一致。
- **设备锁**：`upgrader.unlock(confirm=callable(record) -> bool)` 返回 `UnlockCommandResult`；传入 `confirm` 才允许删除 `STALE` 锁，不传则只检查。
- **版本与配置读取**：`upgrader.get_current_versions()` 默认只读；显式传 `allow_temporary_co0_high=True` 才允许在读取失败时临时置高 CO0 并自动恢复（不使能机械臂）。另有 `get_target_versions()`、`get_config_items()`、`set_config_item()` / `set_config_items()`；配置写入校验失败时不修改配置文件。
- 完整可运行示例见 [`examples/library_usage.py`](examples/library_usage.py)。
- 详细参数、结果模型、取消与日志接入说明见 [Python API 接入指南](docs/API_INTEGRATION.md)。

## 只读诊断

升级前可用诊断脚本读取一台控制器的身份与版本，用于核对 SDK 返回结构：

```bash
python scripts/read_device_versions.py --ip 192.168.1.76
python scripts/read_device_versions.py --ip 192.168.1.76 --json
```

脚本只调用只读接口：不使能、不运动、不写参数、不调用 `clean_error()`、不改驱动、不重启控制器。每项独立捕获异常，单项失败不影响其余项；全部成功退出码 `0`，任一项失败 `1`，参数或依赖错误 `2`。

控制器未使能或处于急停 IO 错误时，生产预检默认会因 servo/end_io 版本不可读而阻断。确需在未使能状态预检时，可在配置文件中显式设置 `common.preflight_co0 = true`；CLI 不提供临时开关。该路径只切换 CO0 可逆数字输出，读取身份/版本后恢复原值，**不使能、不运动**；默认关闭，详见 [配置规范](docs/CONFIGURATION.md) 与 [升级流程 §9](docs/UPGRADE_FLOW.md)。

## 文档索引

- [架构设计](docs/ARCHITECTURE.md)
- [静态架构视图](docs/ARCHITECTURE_DIAGRAMS.md)
- [项目结构与流程总图](docs/PROJECT_MAP.md)
- [升级流程与状态机](docs/UPGRADE_FLOW.md)
- [模块接口](docs/MODULES.md)
- [驱动烧写协议](docs/DRIVER_FLASH.md)
- [配置与升级包规范](docs/CONFIGURATION.md)
- [Python API 接入指南](docs/API_INTEGRATION.md)
- [版本发布流程](docs/RELEASING.md)
- [AI Agent 规则](AGENTS.md)

## 重要限制

串口私有协议、Boot 时序、CRC16 参数、Ymodem 细节及 SDK 版本返回结构，必须以硬件团队提供的正式协议资料、现有可运行工具和实际设备行为为准。未确认的字段不得由开发者或 AI Agent 猜测实现。

驱动烧写相关事实与约束见 [驱动烧写协议](docs/DRIVER_FLASH.md)。
