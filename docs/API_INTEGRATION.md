# API_INTEGRATION.md — Python API 接入指南

本文面向需要把 `xarm-upgrader` 集成到自有 Python 程序、服务或平台中的开发者，说明公开 API、调用方式、取消、日志、结果结构和设备锁处理边界。

CLI 用法见 [项目说明](index.md)；配置项与升级包规范见 [CONFIGURATION.md](CONFIGURATION.md)；完整升级流程见 [UPGRADE_FLOW.md](UPGRADE_FLOW.md)。

## 1. 接入边界

- Python 版本要求：`>=3.11,<3.15`（支持 3.11–3.14，建议 3.11）。
- 工具提供**同步、阻塞**的 Python API；调用方等待方法返回，工具内部严格逐台、逐模块、逐轴串行，不启动线程或 asyncio 事件循环。
- 升级前必须准备配置文件、升级包目录和驱动烧写工具目录；缺失或不匹配会在连接设备前失败。
- 设备连接、架构校验、身份/SN/机型/控制器校验、版本校验、包校验和设备锁均由工具内部执行，调用方不能通过 API 绕过。
- 单台设备在连接、预检、升级、重启或复检阶段的失败会记录在返回结果中，不会让整个批次抛出异常；操作员取消会停止后续设备，并在结果中标记 `cancelled`。
- 导入 `xarm_upgrader` 不会配置全局日志、不会安装信号处理器，也不会修改解释器的全局设置。
- 包公开导出状态化门面 `XarmUpgrader`、函数式 `run_upgrade()`、`__version__`，以及结果契约（所有操作结果类型、`Version`/`DeviceVersions`/`AxisVersion` 等值类型、`ArmModel`、`ErrorCode`/状态枚举、`LockRecord`/`LockState`、`UpgradeAbort`）。结果契约同时由 `xarm_upgrader.results` 拥有并从包根重导出；CLI 与 Python 接入共用同一个门面。除这些公开导出外，内部实现不对接入方承诺稳定接口。

## 2. 安装

在宿主项目中安装工具并启用真实设备所需的额外依赖：

```bash
python -m pip install "xarm-upgrader[device] @ git+https://github.com/garmin954/xarm_upgrader.git@main"
```

本地开发可使用可编辑安装：

```bash
python -m pip install -e ".[device]"
```

如果宿主使用 `pyproject.toml` 管理依赖：

```toml
[project]
dependencies = [
    "xarm-upgrader[device] @ git+https://github.com/garmin954/xarm_upgrader.git@main",
]
```

真实设备操作需要 `device` 额外依赖（Paramiko、pyserial、xarm-python-sdk）；只做配置或本地资源检查时可以按实际环境安装。

## 3. 快速开始

使用状态化门面 `XarmUpgrader` 初始化配置、目标 IP 和日志设置：

```python
import logging

from xarm_upgrader import UpgradeAbort, XarmUpgrader
from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.exit_codes import exit_code_for_batch, exit_code_for_error

logging.basicConfig(level=logging.INFO)

upgrader = XarmUpgrader(
    ips=["192.168.1.101"],
    config="upgrade_config.ini",
    log="log",  # 日志目录；也可传 logging.Logger 或 ProgressReporter
)
upgrader.add_ip("192.168.1.102")

token = CancellationToken()  # 宿主取消入口调用 token.cancel("...")

try:
    result = upgrader.run(cancellation=token)
except UpgradeAbort as exc:
    # 批次开始前的配置、目标或本地资源错误。
    raise SystemExit(int(exit_code_for_error(exc)))

for device in result.devices:
    print(device.ip, device.state.value, device.error_code)

raise SystemExit(int(exit_code_for_batch(result)))
```

如果希望调用前单独检查本地资源，可使用与 `upgrader.run()` 相同的预检服务：

```python
from xarm_upgrader.application.preflight_service import PreflightService

report = PreflightService().validate_local_resources(upgrader.config)
```

`upgrader.run()` 内部仍会再次执行本地资源预检，这一步不会连接设备。

完整可运行示例见 [`examples/library_usage.py`](https://github.com/garmin954/xarm_upgrader/blob/main/examples/library_usage.py)。

## 4. 公开 API

包根导出门面、函数式入口、版本与公开结果契约；结果契约也可直接从 `xarm_upgrader.results` 导入：

```python
from xarm_upgrader import (
    ArmModel,
    AxisVersion,
    BatchResult,
    CurrentVersionsResult,
    DeviceCurrentVersions,
    DeviceRebootResult,
    DeviceState,
    DeviceUnlockResult,
    DeviceUpgradeResult,
    DeviceVersions,
    ErrorCode,
    LockRecord,
    LockState,
    ModuleResult,
    ModuleState,
    RebootCommandResult,
    UnlockCommandResult,
    UpgradeAbort,
    UpgradeItemType,
    Version,
    XarmUpgrader,
    __version__,
    run_upgrade,
)
```

### 4.0 函数式入口 `run_upgrade()`

与需求中的简洁调用一致，直接返回每台设备一个结果字典的列表：

```python
run_upgrade(
    config_path: str | Path = "upgrade_config.ini",
    *,
    ip: str | None = None,
    ip_file: str | Path | None = None,
    log: logging.Logger | ProgressReporter | str | Path | None = None,
    cancellation: CancellationCheck | None = None,
    project_root: str | Path | None = None,
) -> list[dict[str, Any]]
```

```python
result = run_upgrade()  # 读取配置中的默认 ip_file（默认 ips.txt）
result = run_upgrade("upgrade_config.ini", ip="192.168.1.101")
```

- 目标优先级与 CLI 一致：显式 `ip` > `ip_file` > 配置中的 `common.ip_file`。
- 每个设备字典由 `DeviceUpgradeResult.to_dict()` 生成，包含 `ip`、`arm_sn`、
  `arm_model`、`xarm_type`、`controller_sn`、`state`、`duration_s`、
  `error_code`、`message`、`modules` 等字段；每个模块字典包含 `current_version`、
  `target_version`、`verified_version` 以及 Servo 的逐轴前后版本
  `current_axis_versions` / `verified_axis_versions`。
- 单台设备失败写入对应字典，不抛出异常；配置/本地资源等批次开始前错误仍抛 `UpgradeAbort` 子类。
- `log=None` 时与 `XarmUpgrader` 一样使用包 logger `xarm_upgrader`（不自动写文件日志）；
  需要文件日志时传日志目录或宿主 `logging.Logger`。也可直接使用下一节的 `XarmUpgrader`。

旧的内部结果路径（如 `xarm_upgrader.domain.models.results` 与各 `application/*_command` 模块）保留 re-export 兼容，但新接入应使用包根或 `xarm_upgrader.results`。

### 4.1 `XarmUpgrader` 构造

将配置、目标 IP、日志/进度输出收敛到一个对象中。前四个构造参数支持按 `XarmUpgrader(ips, config, log, ip_file)` 的位置顺序传入，也支持关键字传入：

```python
XarmUpgrader(
    ips: Sequence[str] | str | None = None,
    config: AppConfig | str | Path | None = None,
    log: logging.Logger | ProgressReporter | str | Path | None = None,
    ip_file: str | Path | None = None,
    *,
    project_root: str | Path | None = None,
)
```

构造参数：

| 参数 | 说明 |
| --- | --- |
| `ips` | 初始目标 IP，支持单个 IP 字符串或 IP 序列；规范化为 IPv4 并去重，保留顺序。 |
| `config` | 已加载的 `AppConfig`、配置文件路径，或 `None`（默认加载 `upgrade_config.ini`）。配置在构造时完成校验；非法或缺失配置抛出 `ConfigurationError`。来自 `load_config_text()` 的内联 `AppConfig` 可用于升级和版本查询，但没有持久化文件，配置项读写方法会抛出 `ConfigurationError`。 |
| `log` | 自动兼容多种类型：`logging.Logger` 会转换为 `LoggingProgressReporter`；实现了 `ProgressReporter` 协议的对象直接使用；`str`/`Path` 视为日志目录，每次设备操作通过 `logging_run()` 写入一份 `batch_<时间戳>_summary.log` 汇总日志和按设备 IP 拆分的 `<ip>.log` 明细日志（相对路径相对于配置根目录解析，操作结束移除本次 handler）；`None` 使用包 logger `xarm_upgrader` 默认行为。 |
| `ip_file` | 可选 IP 文件；仅当未提供有效显式 `ips` 时解析作为初始目标，相对路径相对于配置根目录解析。空行和 `#` 开头的行忽略，格式错误的行报配置错误。 |
| `project_root` | 仅用于构造时加载配置的路径基准；未传 `config` 或传相对配置路径时生效。 |

公开构造接口不暴露设备工厂 seam；设备适配器只在内部组合点注入，测试、诊断脚本和正式接入不能通过公开 API 替换设备连接实现。

目标规则：

- 构造时目标来源：显式非空 `ips` → `ip_file` → 空列表；两者同时提供时以 `ips` 为准，`ip_file` 仅记录路径不解析。
- `add_ip(ip)` 规范化并追加到内存目标列表，重复 IP 不重复添加，**不会写回 `ip_file`**；非法 IP 抛出 `ConfigurationError`。
- `run()`、`reboot()`、`unlock()`、`get_current_versions()` 不传目标参数（或传空字符串/空序列）时，使用对象持有的全部目标 IP。
- 显式传入一个 IP 或 IP 序列时，仅本次操作使用该子集，不修改对象的内部目标列表。
- 对象没有任何目标时调用设备操作会抛出 `ConfigurationError`，不会隐式读取配置默认 IP 文件。
- 目标 IP 仍是每次操作重新连接、重新识别和校验，不缓存设备连接或版本状态。

### 4.2 `run()` 升级

执行一次串行升级批次：

```python
upgrader.run(
    ips: Sequence[str] | str | None = None,
    *,
    cancellation: CancellationCheck | None = None,
    skip_controller_reboot: bool = False,
) -> BatchResult
```

行为说明：

- 不传 `ips`（或传空字符串/空序列）时使用对象持有的全部目标；传入单个 IP 或 IP 序列时只处理该子集，不修改对象目标列表。
- 使用构造时加载的配置；本地资源预检先于任何设备连接，坏包、缺包或路径错误抛出 `ResourceValidationError` 等 `UpgradeAbort` 子类，此时不会连接设备。
- 每台设备按输入顺序逐台执行，单台失败不阻止后续设备；只有取消会阻止尚未开始的设备。
- `skip_controller_reboot=True` 仅跳过全部模块成功后的控制器整机重启，仍在当前会话执行最终版本复检与复检后清理，并在设备结果 `message` 中记录 `controller reboot skipped by request`；默认 `False`，保持生产流程最多重启一次。Studio 安装后的 Studio 服务重启与版本校验不受该参数影响。
- 返回 `BatchResult`，详见第 6 节。
- 单台设备失败不会从 `run()` 抛出；不要把 `try/except UpgradeAbort` 当成单台失败的处理方式，应检查 `result.devices` 中的状态和错误码。

示例：

```python
result = upgrader.run()
result = upgrader.run("192.168.1.101")
result = upgrader.run(["192.168.1.101", "192.168.1.102"], cancellation=token)
result = upgrader.run(skip_controller_reboot=True)
```

### 4.3 `reboot()` 主动重启

逐台校验控制器、获取设备锁、下发一次重启并等待设备重新可达：

```python
upgrader.reboot(
    ips: Sequence[str] | str | None = None,
    *,
    cancellation: CancellationCheck | None = None,
) -> RebootCommandResult
```

行为说明：

- 不传 `ips` 时处理对象持有的全部目标；传入单个 IP 或 IP 序列时只处理该子集。
- 对象没有任何目标，且本次也未传入 `ips` 时抛出 `ConfigurationError`，不会隐式使用配置默认 IP 文件。
- 与升级流程共用架构、身份、SN/机型/控制器、版本校验门禁，但**不解析升级包**，因为本命令不安装任何内容。
- 校验通过后才获取设备锁；每台设备只下发一次 `sudo reboot`，不重试、不自动再次重启。
- 在 `config.common.reboot_wait_s` 内等待 TCP 22、SSH、Studio 端口和 SDK 重新可达。
- 单台失败不阻止后续 IP；取消会停止后续设备。等待恢复期间取消时，重启命令可能已经下发，需要现场确认控制器状态。
- 返回 `RebootCommandResult`，其中每台设备对应一个 `DeviceRebootResult`。

最小调用：

```python
result = upgrader.reboot()  # 重启构造/添加的全部目标
result = upgrader.reboot("192.168.1.101")
for device in result.devices:
    print(device.ip, device.attempted, device.ready, device.error_code)
```

### 4.4 `unlock()` 设备锁检查与删除

逐台检查设备锁；仅在显式确认后删除同一客户端的 `STALE` 锁：

```python
upgrader.unlock(
    ips: Sequence[str] | str | None = None,
    *,
    confirm: Callable[[LockRecord], bool] | None = None,
    cancellation: CancellationCheck | None = None,
) -> UnlockCommandResult
```

行为说明：

- 不传 `ips` 时处理对象持有的全部目标；传入单个 IP 或 IP 序列时只处理该子集。
- 对象没有任何目标，且本次也未传入 `ips` 时抛出 `ConfigurationError`。
- 删除前先执行架构、身份和版本校验；不解析升级包。
- 传入 `confirm` 时，对 `STALE` 锁调用 `confirm(record)`；只有返回真才尝试删除。不传 `confirm` 时只检查，不删除任何锁。
- `HELD`、`FOREIGN`、`UNREADABLE` 一律拒绝删除，结果中返回 `DEVICE_BUSY`。
- 删除前会重新检查锁记录；只有记录内容与检查时一致、仍属于本客户端的 `STALE` 锁才会删除。
- 单台失败不阻止后续 IP；取消会停止后续设备。
- 返回 `UnlockCommandResult`，其中每台设备对应一个 `DeviceUnlockResult`。

示例：让宿主界面或交互终端确认删除：

```python
from xarm_upgrader import LockRecord


def confirm(record: LockRecord) -> bool:
    answer = input(
        f"Remove stale lock pid={record.pid} task={record.task_id} "
        f"client={record.client_id} started_at={record.started_at}? "
        "Type 'remove': "
    )
    return answer.strip().lower() == "remove"


result = upgrader.unlock(confirm=confirm)
result = upgrader.unlock("192.168.1.101", confirm=confirm)
for device in result.devices:
    print(device.ip, device.lock_state, device.removed, device.message)
```

> 不要在没有操作员确认的情况下让回调固定返回 `True`。该接口用于清理遗留锁，不应作为并发绕过或自动删除锁的手段。

### 4.5 `get_current_versions()` 当前版本

逐台读取当前六类版本（`firmware`、`studio`、`servo`、`end_io`、`safe`、`pwr`）：

```python
upgrader.get_current_versions(
    ips: Sequence[str] | str | None = None,
    *,
    allow_temporary_co0_high: bool = False,
    cancellation: CancellationCheck | None = None,
) -> CurrentVersionsResult
```

行为说明：

- 不传 `ips` 时读取对象持有的全部目标；传入单个 IP 或 IP 序列时只读取该子集。
- 对象没有任何目标，且本次也未传入 `ips` 时抛出 `ConfigurationError`。
- 连接后先校验架构、身份、机型与控制器；读取范围固定为全部六类模块，不受 `common.items` 限制。
- **默认只读**：`allow_temporary_co0_high=False` 时不写 CO0，也不调用 `motion_enable`、`set_mode`、`set_state`。
- **先读再判断**：无论该参数取值，都会先尝试直接读取六类版本；读取成功时不触碰 CO0。
- 仅当直接读取失败且调用方显式传入 `allow_temporary_co0_high=True` 时，才进入 CO0 辅助流程：
  1. 获取设备锁，置高 CO0（校验 GPIO 模块与通用输出配置）；
  2. 轮询重读六类版本；
  3. **无论成功或失败**，恢复 CO0 原值；恢复失败记为 `VERIFICATION_FAILED`。
- 该流程只写 CO0 这一个可逆数字输出，不使能机械臂，不调用 `motion_enable`、`set_mode`、`set_state` 或任何运动接口。
- 调用方在传入 `allow_temporary_co0_high=True` 前仍应确认现场安全；该参数不能由未确认现场安全的 UI 默认开启。
- Studio 读取失败按原有约定记录在 `warnings` 中，`versions.studio` 为 `None`。
- 单台失败不阻止后续设备；取消会停止后续设备，并在结果中标记 `cancelled`。
- 返回 `CurrentVersionsResult`，详见第 6 节。

示例：

```python
result = upgrader.get_current_versions(
    allow_temporary_co0_high=False,  # 默认只读；需要读取失败后临时置高 CO0 时再确认开启
)
for device in result.devices:
    if device.versions is None:
        print(device.ip, device.error_code, device.message)
        continue
    versions = device.versions
    print(
        device.ip,
        versions.firmware,
        versions.studio,
        [item.version.raw for item in versions.servo],
        versions.end_io,
        versions.safe,
        versions.pwr,
        device.temporary_enable_used,
    )
```

### 4.6 配置读取与修改

以下方法均使用对象构造时持有的配置文件，不需要再传入 `config_path` 或 `project_root`；修改成功后重新加载对象配置。

#### `get_target_versions()`

返回当前配置 `[Versions]` 中待升级的目标版本，按模块名索引：

```python
targets = upgrader.get_target_versions()
```

返回值示例：

```python
{
    "firmware": "2.8.2",
    "studio": "2.8.2",
    "servo": "5.0.19",
    "end_io": "3.1.7",
    "safe": "5.6.15",
    "pwr": "5.6.11",
}
```

值已规范化；只返回配置中实际存在的目标项。配置校验失败会抛出 `ConfigurationError`。

#### `get_config_items()`

读取当前配置文件的全部配置项，返回 `section -> key -> 原始字符串值`：

```python
items = upgrader.get_config_items()
print(items["common"]["retry"])
```

返回前先执行完整配置校验；缺失、未知或非法配置会抛出 `ConfigurationError`。返回值仅包含文件中实际存在的 section 和键；注释不会包含在结果中。

#### `set_config_item()` / `set_config_items()`

修改或新增配置项：

```python
updated = upgrader.set_config_item("common", "reboot_wait_s", "120")
updated = upgrader.set_config_items(
    {"common": {"preflight_co0": False}, "Versions": {"firmware_xarm": "2.8.2"}}
)
```

方法签名：

```text
set_config_item(section: str, key: str, value: ConfigValue) -> dict[str, dict[str, str]]
set_config_items(updates: Mapping[str, Mapping[str, ConfigValue]]) -> dict[str, dict[str, str]]
```

其中 `ConfigValue = str | int | float | bool | Path`。

行为说明：

- `set_config_items()` 支持一次提交多个 section/key；全部修改先合并，再对完整结果执行与 `load_config()` 相同的校验。
- 校验失败时不修改原文件；成功后通过同目录临时文件原子替换写回，并重新加载对象配置。
- 修改已有键时保留周围注释、空行和其它 section 内容；新增缺失键时追加到对应 section，新增 section 时追加到文件末尾。
- 传入额外参数/新键（例如 `common.preflight_co0=true`）仍需通过配置加载器校验；未知键（包括已改为代码常量的 `command_timeout_s`）、未知 section、非法版本等都会拒绝写入。
- 布尔值写为 `true`/`false`；路径与数字转换为字符串。值不能包含换行。
- 返回修改后的全部配置项，结构与 `get_config_items()` 相同。

示例：

```python
upgrader.set_config_item("common", "reboot_wait_s", "120")
updated = upgrader.set_config_items(
    {
        "common": {"preflight_co0": False},
        "Versions": {"firmware_xarm": "2.8.2"},
    }
)
print(updated["Versions"]["firmware_xarm"])
print(upgrader.get_target_versions())
```

### 4.7 只读属性与综合示例

| 属性 | 说明 |
| --- | --- |
| `config` | 当前已校验配置；通过 `set_config_item()` / `set_config_items()` 修改后自动更新。 |
| `ips` | 当前持有的目标 IP 元组（规范化并去重，保留顺序）。 |
| `ip_file` | 构造时记录的 IP 文件路径；未提供时为 `None`。 |

综合示例：

```python
import logging

from xarm_upgrader import LockRecord, XarmUpgrader

logging.basicConfig(level=logging.INFO)

upgrader = XarmUpgrader(
    ["192.168.1.76"],
    "upgrade_config.ini",
    "log",  # 也可传 logging.Logger 或 ProgressReporter
    "ips.txt",  # 显式 ips 已提供时仅记录路径
)
upgrader.add_ip("192.168.1.77")

upgrade_result = upgrader.run()  # 升级全部持有目标
upgrader.reboot()  # 重启全部持有目标
upgrader.reboot("192.168.1.76")  # 仅重启指定设备
upgrader.reboot(["192.168.1.76", "192.168.1.77"])  # 指定多台


def confirm(record: LockRecord) -> bool:
    return input(f"remove stale lock pid={record.pid}? type 'remove': ").strip() == "remove"


upgrader.unlock(confirm=confirm)  # 检查全部目标
upgrader.unlock("192.168.1.76", confirm=confirm)  # 仅处理指定设备
versions = upgrader.get_current_versions()
versions_with_assist = upgrader.get_current_versions(
    "192.168.1.76",
    allow_temporary_co0_high=True,
)
```

## 5. 取消、日志与进度

### 5.1 取消

`CancellationToken` 是协作式取消令牌：

```python
from xarm_upgrader.application.cancellation_service import CancellationToken

token = CancellationToken()
token.cancel("host requested cancellation")
```

- 宿主在自己的取消入口调用 `cancel(reason)`，不要直接抛异常或强杀线程。
- 工具只在定义好的安全边界读取取消标志并停止；不会强杀 Boot/Ymodem 传输或远端烧写过程。
- 取消后返回的结果中 `cancelled=True`，已处理的设备状态可能为 `STOPPED`，未开始的设备不会出现在 `result.devices` 中。
- 取消不是设备失败，`result.succeeded` 为 `False`，但不要把 `STOPPED` 当成设备损坏或升级失败处理。
- `run()`、`reboot()`、`unlock()`、`get_current_versions()` 都支持 `cancellation=token`。

如果是命令行式宿主，需要与 CLI 相同的 Ctrl+C 语义，可以使用 `CancellationService`：

```python
from xarm_upgrader.application.cancellation_service import CancellationService

with CancellationService(token).install_sigint_handler():
    result = upgrader.run(cancellation=token)
```

`install_sigint_handler()` 会恢复原处理器；它不会在处理器中抛 `KeyboardInterrupt`。服务或 GUI 宿主不要安装它，避免覆盖宿主自己的信号处理。

### 5.2 默认日志

`XarmUpgrader` 的 `log=None` 会把进度事件写入 Python 标准日志 logger `xarm_upgrader`，宿主用自己的 `logging` 配置接收即可：

```python
import logging

from xarm_upgrader import XarmUpgrader

logging.basicConfig(level=logging.INFO)
upgrader = XarmUpgrader(ips=["192.168.1.101"], config="upgrade_config.ini", log=None)
```

需要静默运行时，传入内置静默实现：

```python
from xarm_upgrader import XarmUpgrader
from xarm_upgrader.progress import NULL_PROGRESS_REPORTER

upgrader = XarmUpgrader(
    ips=["192.168.1.101"],
    config="upgrade_config.ini",
    log=NULL_PROGRESS_REPORTER,
)
```

### 5.3 使用内置文件日志

使用 `XarmUpgrader(log=日志目录)` 时，每次操作都会在日志目录生成两类文件，并附加控制台/文件 handler，操作结束后自动移除：

- `batch_<时间戳>_summary.log`：本次批次的汇总日志，包含批次开始/结束/取消、每台设备的计划摘要与最终结果；
- `<ip>.log`：按设备 IP 独立生成的明细日志，记录该设备的全部进度、版本读取、安装/烧录、重启复检与失败原因（同一 IP 的后续操作追加写入并按大小轮转）。

两类文件均为 `[时间] [级别] [IP] [模块] 具体内容` 格式并经过相同脱敏处理：

```python
from xarm_upgrader import XarmUpgrader

upgrader = XarmUpgrader(
    ips=["192.168.1.101"],
    config="upgrade_config.ini",
    log="log",  # 相对路径按配置根目录解析
)
upgrader.run()
```

日志目录相对路径按配置根目录解析。`logging_run()` 只管理自己附加的 handler，退出上下文时移除并恢复 logger 级别；不会替换宿主已有的 handler。

### 5.4 接入宿主日志

如果已有宿主 logger，可以直接传给 `XarmUpgrader`：

```python
import logging

from xarm_upgrader import XarmUpgrader

host_logger = logging.getLogger("host.xarm")
upgrader = XarmUpgrader(
    ips=["192.168.1.101"],
    config="upgrade_config.ini",
    log=host_logger,
)
```

也可以传入实现了 `ProgressReporter` 协议的对象（`for_device(ip, upgrade_module) -> ProgressLogger`）接管进度事件；协议定义见 `src/xarm_upgrader/progress.py`。

## 6. 结果模型

本节的公开结果类型均从 `xarm_upgrader` 或 `xarm_upgrader.results` 导入；旧内部路径仅作兼容保留。

### 6.1 升级结果 `BatchResult`

| 字段/属性 | 说明 |
| --- | --- |
| `devices` | 实际开始处理的设备结果元组；取消后未开始的设备不在其中。 |
| `started_at` / `finished_at` | 带时区的 UTC 时间。 |
| `duration_s` | 批次耗时（秒）；起止时间缺失时为 `None`。 |
| `warnings` | 批次级警告（例如会话关闭或锁释放失败）。 |
| `cancelled` | 是否由操作员取消；取消的批次不视为完成。 |
| `succeeded` | `not cancelled and 所有设备 succeeded`。 |
| `successful_devices` / `failed_devices` | 按 `DeviceUpgradeResult.succeeded` 过滤出的设备元组。 |

`DeviceUpgradeResult` 字段：

| 字段/属性 | 说明 |
| --- | --- |
| `ip` | 设备 IP。 |
| `state` | 设备最终状态：`SUCCESS`、`NO_UPGRADE_REQUIRED`、`BLOCKED`、`FAILED` 或 `STOPPED`。 |
| `modules` | 模块结果元组，详见下文 `ModuleResult`。 |
| `error_code` | 设备级错误码；成功或无需升级时为 `None`。 |
| `message` | 设备级可读说明；锁释放告警也可能追加在这里。 |
| `started_at` / `finished_at` | 该设备处理的起止时间。 |
| `duration_s` | 该设备耗时（秒）。 |
| `succeeded` | 只有 `SUCCESS` 与 `NO_UPGRADE_REQUIRED` 为真。 |
| `arm_sn` / `arm_model` | 机械臂 SN 与机型；预检读到身份后即使后续校验失败也会回填，连接或读取身份前失败时为 `None`。 |
| `xarm_type` | 按 SDK 轴数生成的机型字符串，例如 `xarm5` / `xarm6` / `xarm7`；尚未读取身份时为 `None`。 |
| `controller_sn` | 控制器 SN；同样在读取身份后回填，尚未读取时为 `None`。 |

`ModuleResult` 字段：

| 字段 | 说明 |
| --- | --- |
| `item` | 模块标识：`firmware`、`studio`、`servo`、`end_io`、`safe`、`pwr`。 |
| `state` | 最终模块状态，常见值为 `VERIFIED`、`SKIPPED`、`FAILED`、`STOPPED`、`PENDING`。 |
| `current_version` | 升级前版本；无法读取时为 `None`。 |
| `target_version` | 配置目标版本。 |
| `verified_version` | 重启复检得到的版本。 |
| `error_code` | 模块级错误码。 |
| `message` | 模块级说明。 |
| `output_tail` | 远端输出的已脱敏尾部片段，仅用于诊断，不参与成功判定。 |
| `current_axis_versions` | 仅 Servo：升级前逐轴 `AxisVersion` 元组；其它模块为空。 |
| `verified_axis_versions` | 仅 Servo：重启复检后逐轴 `AxisVersion` 元组；未复检或其它模块为空。 |

`ModuleResult.to_dict()`、`DeviceUpgradeResult.to_dict()`、`BatchResult.to_dict()` 返回 JSON 友好的字典（版本为规范化字符串，枚举为 `.value`，时间为 ISO 8601 字符串）；`BatchResult.to_device_dicts()` 返回每台设备一个字典的列表。

调用方应使用 `state`、`error_code` 和 `ErrorCode` 枚举做机器判断，不要解析 `message` 文本或异常字符串。错误码定义见 `src/xarm_upgrader/domain/enums/errors.py`。

### 6.2 重启结果 `RebootCommandResult`

| 字段/属性 | 说明 |
| --- | --- |
| `devices` | `DeviceRebootResult` 元组。 |
| `warnings` | 锁释放失败或会话关闭失败等告警。 |
| `cancelled` | 是否被取消。 |
| `succeeded` | 未取消且所有设备均成功。 |
| `ready_devices` | 重启成功并重新可达的设备。 |

`DeviceRebootResult` 字段：`ip`、`attempted`、`ready`、`waited_s`、`error_code`、`message`；`succeeded` 仅在已下发重启、设备重新可达且没有错误码时为真。

### 6.3 解锁结果 `UnlockCommandResult`

| 字段/属性 | 说明 |
| --- | --- |
| `devices` | `DeviceUnlockResult` 元组。 |
| `warnings` | 会话关闭失败等告警。 |
| `cancelled` | 是否被取消。 |
| `succeeded` | 未取消且所有设备均成功。 |

`DeviceUnlockResult` 字段：`ip`、`lock_state`、`record`、`removed`、`requires_confirmation`、`error_code`、`message`。`lock_state` 取值来自 `LockState`：`ABSENT`、`HELD`、`STALE`、`UNREADABLE`、`FOREIGN`；只有锁不存在或本机 `STALE` 锁已被确认删除时，`succeeded` 才为真。

### 6.4 当前版本结果 `CurrentVersionsResult`

| 字段/属性 | 说明 |
| --- | --- |
| `devices` | `DeviceCurrentVersions` 元组。 |
| `warnings` | 会话关闭或锁释放失败的批次级警告。 |
| `cancelled` | 是否被取消。 |
| `succeeded` | 未取消且所有设备 `succeeded`。 |

`DeviceCurrentVersions` 字段/属性：

| 字段/属性 | 说明 |
| --- | --- |
| `ip` | 设备 IP。 |
| `versions` | 成功时为 `DeviceVersions`（包含 `firmware`、`studio`、`servo`、`end_io`、`safe`、`pwr`）；失败时为 `None`。 |
| `warnings` | 本次读取警告，例如 Studio 版本读取失败。 |
| `temporary_enable_used` | 是否执行过临时置高 CO0 流程（流程结束前已自动恢复）。 |
| `error_code` | 失败时的稳定错误码；成功时为 `None`。 |
| `message` | 失败时的可读原因。 |
| `succeeded` | `error_code is None and versions is not None`。 |

`versions.servo` 是 `AxisVersion` 元组，每项包含 `axis` 与 `Version`；其余五类为单个 `Version | None`。

## 7. 异常与退出码

API 的预期错误分为两类：

1. **批次/操作开始前抛出 `UpgradeAbort` 子类**：例如配置错误 `ConfigurationError`、本地资源错误 `ResourceValidationError`。`XarmUpgrader` 构造时配置无效、无目标 IP、或调用配置更新方法校验失败也会抛出 `ConfigurationError`；此时不会进入设备操作或不会修改配置文件。
2. **单台设备失败写入结果**：通过 `DeviceUpgradeResult.state`、`DeviceUpgradeResult.error_code`、`ModuleResult.error_code` 或 `DeviceCurrentVersions.error_code` 获取，不抛出到调用方。当前版本读取缺少 CO0 输出控制使用 `DEVICE_CONTROL_FAILED`，CO0 恢复失败使用 `VERIFICATION_FAILED`。

如果宿主需要与 CLI 相同的退出码语义，可使用工具提供的映射函数：

```python
from xarm_upgrader import UpgradeAbort
from xarm_upgrader.exit_codes import exit_code_for_batch, exit_code_for_error

try:
    result = upgrader.run()
except UpgradeAbort as exc:
    code = exit_code_for_error(exc)
else:
    code = exit_code_for_batch(result)
```

约定：成功为 `0`，一般失败/取消为 `1`，配置或本地资源错误为 `2`。`reboot()`、`unlock()`、`get_current_versions()` 不提供专用退出码函数，宿主可用 `0 if result.succeeded else 1` 表达成功/失败；配置更新方法抛出的 `ConfigurationError` 按配置错误处理。

## 8. 目标与配置约定

- 构造 `XarmUpgrader` 时，`config` 可为已加载的 `AppConfig`、配置文件路径或 `None`；配置会在构造阶段完成全部结构、键名、数值、路径和版本校验，非法值在任何设备 I/O 之前失败。
- 构造时未传 `config` 会按 `project_root` 与默认 `upgrade_config.ini` 加载；后续操作全部使用对象持有的配置快照，配置更新方法成功写回后直接切换到写后校验的快照。
- 目标优先级为显式 `ips` > `ip_file` > 空；`add_ip()` 只修改内存目标列表，不写回 `ip_file`，也不会隐式读取配置默认 IP 文件。
- `get_target_versions()` 从当前配置快照派生；`get_config_items()`、`set_config_item()`、`set_config_items()` 读取或修改对象当前配置文件，写入前按完整配置重新校验并原子替换。通过 `load_config_text()` 加载的内联配置没有配置文件，上述文件读写方法抛出 `ConfigurationError`，但快照查询与升级仍可用。
- `log=目录` 的相对日志目录相对于配置根目录解析；每次操作临时挂载批次汇总与设备明细 handler，操作结束移除，不覆盖宿主已有 handler。
- 配置文件内的包目录、烧写工具目录、日志目录和 IP 文件路径相对于项目根目录解析，并受路径逃逸保护。
- `common.items` 只控制模块启停，不能改变固定升级顺序：Firmware → Studio → Servo → End IO → Safe → PWR。
- 版本策略、跨 major 阻断、驱动烧写前置条件及配置字段详见 [CONFIGURATION.md](CONFIGURATION.md) 和 [MODULES.md](MODULES.md)。
- 公开 API 不提供设备工厂覆盖参数；调用方不得绕过组合点、直接调用升级器或修改内部状态来绕过设备身份、架构、版本、包校验及设备锁。

## 9. 集成检查清单

接入到宿主系统前建议确认：

- [ ] 宿主已完成 `logging` 配置，或通过 `XarmUpgrader(log=...)` 显式指定日志输出；日志目录可写且不会覆盖宿主已有 handler。
- [ ] 已明确取消入口由谁调用 `CancellationToken.cancel()`，且宿主的 UI/服务不会直接强杀升级进程。
- [ ] 结果处理检查 `BatchResult.cancelled`、`DeviceUpgradeResult.state`、`error_code` 和 `ModuleResult.state`，不依赖 `message` 文本。
- [ ] 对 `XarmUpgrader` 构造、`run()` 的配置和本地资源预检错误捕获 `UpgradeAbort`，但对单台设备失败按结果对象处理。
- [ ] 使用 `XarmUpgrader` 时已确认构造的 `config`、`ips` / `ip_file` 来源；`add_ip()` 不会持久化到 `ip_file`。
- [ ] 宿主不会同时对同一台控制器发起多个升级、重启或解锁调用；升级期间禁止其他工具操作该控制器。
- [ ] 需要删除 `STALE` 设备锁时，由宿主提供明确的交互确认逻辑，不自动确认。
- [ ] 调用 `get_current_versions()` 时默认保持只读；只有完成现场安全确认后才允许传 `allow_temporary_co0_high=True`（读取失败时临时置高 CO0 并自动恢复，不使能机械臂），并检查结果中的 `temporary_enable_used` 与恢复失败错误。
- [ ] 通过 `set_config_item()` / `set_config_items()` 修改配置前已备份或确认当前配置；写入失败时回读返回值或重新调用 `get_config_items()` 确认状态。
- [ ] 在目标 Windows/Linux 环境和真实控制器上验证连接、权限、SDK 依赖及升级行为后再投入生产。
