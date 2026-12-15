# xarm-upgrader

面向 xArm 控制器与驱动板的批量升级工具。采用同步、逐台、逐模块串行执行方式，提供 CLI 与 Python API。

## 正式支持范围

- 正式支持组合：XF1305 / XI1305 / XS1305 机械臂 + DG1000 Mini 通用控制器。
- 三种机型同属 1305 代际，仅轴数不同：XF1305=5 轴、XI1305=6 轴、XS1305=7 轴。
- 更早代际（XS1303、UF850 等）或未列入支持矩阵的机型仍不得宣称支持；新增机型须完成硬件验证并通过验收。
- 运行平台：Windows / Linux Python 客户端；实际 SDK 平台兼容性必须在目标环境验证。
- 一次运行可处理一个或多个控制器 IP，但严格逐台串行，不并发。

## 升级前安全检查

1. **升级关节驱动前，必须由现场操作人员确认机械臂已断使能。**
2. 保证控制器、机械臂和驱动板供电稳定；升级过程中禁止断电、拔线或重启。
3. 使用与设备型号、控制器架构、目标版本匹配的正式升级包。
4. 升级期间禁止通过其他脚本、SDK 工具或维护工具同时操作同一控制器。
5. 不要在未经硬件工程师确认的情况下中断串口 Boot / Ymodem 传输。
6. 任何包匹配、SN、major 版本、设备架构或硬件识别校验失败，工具必须阻断升级。

## 快速开始

```bash
python -m pip install -e .
python upgrade.py --check
python upgrade.py --ip 192.168.1.101
python upgrade.py --ip-file ips.txt
python upgrade.py --ip 192.168.1.101 --reboot
```

安装后也可在 cmd/PowerShell 直接使用已注册命令（`xarm-upgrader` 与 `xarm_upgrader` 等价）：

```bash
xarm_upgrader -h
xarm_upgrader --check
xarm_upgrader --ip 192.168.1.101
```

`--ip` 与 `--ip-file` 同时提供时，以 `--ip` 为准。默认 IP 文件为 `ips.txt`。

真实固件/Studio/驱动包放在 `packages/`，烧写工具归档放在 `tools/`；两者不纳入版本库（体积大且为厂商制品），请按 [配置规范](docs/CONFIGURATION.md) 在本地放置；`--check` 会报告缺失路径。

## 从 GitHub 直接安装

已安装 Python 3.10+ 的目标机器可直接从 GitHub 安装（真实设备操作需要 `device` 额外依赖）：

```bash
python -m pip install "xarm-upgrader[device] @ git+https://github.com/garmin954/xarm_update.git@main"
```

正式使用建议固定 tag（例如 `v0.1.8`）：

```bash
python -m pip install "xarm-upgrader[device] @ git+https://github.com/garmin954/xarm_update.git@v0.1.8"
```

私有仓库需先完成 GitHub 认证，或改用 SSH：

```bash
python -m pip install "xarm-upgrader[device] @ git+ssh://git@github.com/garmin954/xarm_update.git@main"
```

安装后可直接运行：

```bash
xarm_upgrader -h
xarm_upgrader --check --config /path/to/upgrade_config.ini
```

从 GitHub 安装只包含程序本身；`packages/`、`tools/` 和 `upgrade_config.ini` 仍需按现场环境单独准备，`--config` 建议使用绝对路径。

## 主动重启控制器

需要让控制器重新启动（例如现场恢复）时，使用独立的 `--reboot` 命令：

```bash
python upgrade.py --ip 192.168.1.101 --reboot
python upgrade.py --ip-file ips.txt --reboot
```

行为：

- 必须显式提供 `--ip` 或 `--ip-file`，不会隐式重启默认 IP 文件；
- 与升级预检共用设备门禁：连接 → 架构 → 身份/SN/机型/控制器 → 版本；
  不解析升级包，因为本命令不安装任何内容；
- 校验通过后获取设备锁，只下发一次 `sudo reboot`，并在 `reboot_wait_s`
  内等待 SSH / Studio / SDK 重新可达；
- 单台失败不阻止后续 IP；`--reboot` 与 `--check` 互斥；
- 退出码：全部重新可达为 `0`，任一失败/未就绪/取消为 `1`，参数或配置
  错误为 `2`；
- Ctrl+C 仍只设置取消标志：重启命令下发前会停止；等待恢复期间取消会停止
  等待，已下发的重启可能已经生效，需要现场确认控制器状态。

## 设备锁残留处理

升级/重启会在设备上创建 `/run/xarm_upgrade.lock` 记录持有进程、客户端与任务
ID。进程被强杀或连接中断可能留下 `STALE` 锁；工具不会自动删除，需要人工确认。

```bash
python upgrade.py --ip 192.168.1.101 --unlock
python upgrade.py --ip-file ips.txt --unlock
```

行为：

- 必须显式提供 `--ip` 或 `--ip-file`；与 `--check`、`--reboot` 互斥；
- 先完成架构、身份/SN/机型/控制器、版本校验，再读取设备锁；
- 发现 `STALE` 锁时打印 `pid/task_id/client_id/started_at`，并要求操作员输入
  `remove` 才删除；直接回车、输入其他内容或非交互环境一律不删除；
- 只允许删除同一 `client_id`、PID 已退出且记录内容在检查后未变化的 `STALE` 锁；
- `HELD`、`FOREIGN`、`UNREADABLE` 一律拒绝删除；
- 重启前放锁失败会在日志和设备结果中告警；设备重连成功后会用保留的记录自动重试释放一次。

## 作为 Python SDK 使用

安装到宿主项目（真实设备操作需要 `device` 额外依赖）：

```bash
python -m pip install "/path/to/xarm-upgrader[device]"
```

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

- 公开入口包括函数式 `run_upgrade()` 与状态化门面 `XarmUpgrader`；公开结果契约
  （结果类型、状态、错误码及依赖值类型）由 `xarm_upgrader.results` 拥有并从包根导出。
  `run_upgrade()` 返回每台设备一个 dict 的列表，`BatchResult.to_dict()` /
  `to_device_dicts()` 也可把结果投影为 JSON 友好字典；设备结果包含 `arm_sn`、
  `arm_model`、`controller_sn`、`controller_model`，Servo 模块包含逐轴前后版本
  `current_axis_versions` / `verified_axis_versions`。
- 可用 `XarmUpgrader(ips, config, log, ip_file)` 初始化并复用配置、目标 IP 与日志设置。
  单台设备的失败不会抛异常，而是记录在 `result.devices[*].state` / `error_code`。
  只有批次开始前的配置、本地资源、参数类错误会抛 `UpgradeAbort`。
- `upgrader.add_ip()` 向内存目标追加 IP；`upgrader.run()`、`upgrader.reboot()`、
  `upgrader.unlock()`、`upgrader.get_current_versions()` 不传目标时处理全部持有目标，
  也可传入单个或多个 IP。
- 进度默认写入包 logger `xarm_upgrader`，宿主用标准 `logging` 配置即可接收；
  `log=` 支持 `logging.Logger`、`ProgressReporter`、日志目录路径或 `None`；
  传入 `NULL_PROGRESS_REPORTER` 可静默运行。
- 取消由宿主令牌驱动；工具只在模块边界、重启前等安全边界停止。CLI 可用
  `CancellationService(token).install_sigint_handler()` 获得 Ctrl+C 即时提示。
- 导入 `xarm_upgrader` 不会修改宿主的解释器全局设置，也不会自动安装信号
  处理器或配置全局日志。
- 主动重启：`upgrader.reboot()` 返回 `RebootCommandResult`；门禁、锁与等待
  语义与 CLI `--reboot` 一致。
- 设备锁检查/删除：`upgrader.unlock(confirm=callable(record) -> bool)` 返回
  `UnlockCommandResult`；传入 `confirm` 才允许删除 `STALE` 锁，不传则只检查。
- 当前版本与配置：`upgrader.get_current_versions()`（默认只读；显式传
  `allow_temporary_co0_high=True` 才允许在读取失败时临时置高 CO0 并自动恢复，不使能机械臂）、
  `upgrader.get_target_versions()`、`upgrader.get_config_items()`、
  `upgrader.set_config_item()` / `upgrader.set_config_items()`；后两者校验失败时
  不修改配置文件。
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
- [AI Agent 规则](AGENTS.md)

## 重要限制

串口私有协议、Boot 时序、CRC16 参数、Ymodem 细节及 SDK 版本返回结构，必须以硬件团队提供的正式协议资料、现有可运行工具和实际设备行为为准。未确认的字段不得由开发者或 AI Agent 猜测实现。

驱动烧写相关事实与约束见 [驱动烧写协议](docs/DRIVER_FLASH.md)。
