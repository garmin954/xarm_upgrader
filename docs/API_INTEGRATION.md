# API_INTEGRATION.md — Python API 接入指南

本文面向需要把 `xarm-batch-upgrader` 集成到自有 Python 程序、服务或平台中的开发者，说明公开 API、调用方式、取消、日志、结果结构和设备锁处理边界。

CLI 用法见 [README](../README.md)；配置项与升级包规范见 [CONFIGURATION.md](CONFIGURATION.md)；完整升级流程见 [UPGRADE_FLOW.md](UPGRADE_FLOW.md)。

## 1. 接入边界

- Python 版本要求：`>=3.10`。
- 工具提供**同步、阻塞**的 Python API；调用方等待函数返回，工具内部严格逐台、逐模块、逐轴串行，不启动线程或 asyncio 事件循环。
- 升级前必须准备配置文件、升级包目录和驱动烧写工具目录；缺失或不匹配会在连接设备前失败。
- 设备连接、架构校验、身份/SN/机型/控制器校验、版本校验、包校验和设备锁均由工具内部执行，调用方不能通过 API 绕过。
- 单台设备在连接、预检、升级、重启或复检阶段的失败会记录在返回结果中，不会让整个批次抛出异常；操作员取消会停止后续设备，并在结果中标记 `cancelled`。
- 导入 `xarm_upgrader` 不会配置全局日志、不会安装信号处理器，也不会修改解释器的全局设置。

## 2. 安装

在宿主项目中安装工具并启用真实设备所需的额外依赖：

```bash
python -m pip install "/path/to/xarm-batch-upgrader[device]"
```

本地开发可使用可编辑安装：

```bash
python -m pip install -e ".[device]"
```

如果宿主使用 `pyproject.toml` 管理依赖：

```toml
[project]
dependencies = [
    "xarm-batch-upgrader @ file:///path/to/xarm-batch-upgrader",
]
```

真实设备操作需要 `device` 额外依赖（Paramiko、pyserial、xarm-python-sdk）；只做配置或本地资源检查时可以按实际环境安装。

## 3. 快速开始

以下示例展示最小可用的升级接入流程：

```python
import logging

from xarm_upgrader import run_upgrade
from xarm_upgrader.application.cancellation_service import CancellationToken
from xarm_upgrader.config.loader import load_config
from xarm_upgrader.domain.exceptions import UpgradeAbort
from xarm_upgrader.exit_codes import exit_code_for_batch, exit_code_for_error

logging.basicConfig(level=logging.INFO)

config = load_config("upgrade_config.ini")
token = CancellationToken()  # 宿主取消入口调用 token.cancel("...")

try:
    result = run_upgrade(
        ips=["192.168.1.101"],
        config=config,
        cancellation=token,
    )
except UpgradeAbort as exc:
    # 批次开始前的配置、目标或本地资源错误。
    raise SystemExit(int(exit_code_for_error(exc)))

for device in result.devices:
    print(device.ip, device.state.value, device.error_code)

raise SystemExit(int(exit_code_for_batch(result)))
```

如果希望调用前单独检查本地资源，可使用与 `run_upgrade()` 相同的预检服务：

```python
from xarm_upgrader.application.preflight_service import PreflightService

report = PreflightService().validate_local_resources(config)
```

`run_upgrade()` 内部仍会再次执行本地资源预检，这一步不会连接设备。

完整可运行示例见 [`examples/library_usage.py`](../examples/library_usage.py)。

## 4. 公开 API

包根导出以下接口：

```python
from xarm_upgrader import (
    __version__,
    reboot_controllers,
    run_upgrade,
    unlock_controllers,
)
```

### 4.1 `run_upgrade()`

执行一次串行升级批次。

```python
run_upgrade(
    ips: Sequence[str] | str | None = None,
    *,
    ip_file: str | Path | None = None,
    config_path: str | Path = "upgrade_config.ini",
    project_root: str | Path | None = None,
    config: AppConfig | None = None,
    cancellation: CancellationCheck | None = None,
    factory: DeviceFactory | None = None,
    reporter: ProgressReporter | None = None,
) -> BatchResult
```

参数说明：

| 参数 | 说明 |
| --- | --- |
| `ips` | 显式目标 IP 列表；也可以传入单个 IP 字符串。提供了 `ips` 时优先于 `ip_file` 和配置中的默认 IP 文件。 |
| `ip_file` | IP 文件路径；相对路径相对于配置根目录解析，绝对路径允许使用。空行和以 `#` 开头的行会被忽略，格式错误的行会报配置错误。 |
| `config_path` | 配置文件路径，仅在未传入 `config` 时加载。默认值为 `upgrade_config.ini`。 |
| `project_root` | 配置路径、IP 文件及配置内相对路径的基准目录；仅影响配置加载。未提供时按 `load_config()` 规则解析。 |
| `config` | 已加载并校验的 `AppConfig`；提供后忽略 `config_path` 与 `project_root`。 |
| `cancellation` | 取消检查对象，通常为 `CancellationToken`；不提供时永不取消。 |
| `factory` | 设备会话工厂覆盖点，仅用于测试、诊断或受控扩展；生产接入应省略。自定义实现不得绕过身份、版本、包和设备锁门禁。 |
| `reporter` | 进度输出接口；不提供时写入包 logger `xarm_upgrader`，详见第 5 节。 |

行为说明：

- 目标解析顺序：`ips` → `ip_file` 参数 → `config.common.ip_file`。如果三者都无法提供目标，抛出 `ConfigurationError`。
- 批次开始前完成配置、目标与本地资源检查；发现问题时抛出 `UpgradeAbort` 的子类（例如 `ConfigurationError`、`ResourceValidationError`），此时不会连接设备。
- 每台设备按输入顺序逐台执行，单台失败不阻止后续设备；只有取消会阻止尚未开始的设备。
- 返回 `BatchResult`，详见第 6 节。
- 单台设备失败不会从 `run_upgrade()` 抛出；不要把 `try/except UpgradeAbort` 当成单台失败的处理方式，应检查 `result.devices` 中的状态和错误码。

### 4.2 `reboot_controllers()`

逐台校验控制器、获取设备锁、下发一次重启并等待设备重新可达。

```python
reboot_controllers(
    ips: Sequence[str] | str | None = None,
    *,
    ip_file: str | Path | None = None,
    config_path: str | Path = "upgrade_config.ini",
    project_root: str | Path | None = None,
    config: AppConfig | None = None,
    cancellation: CancellationCheck | None = None,
    factory: DeviceFactory | None = None,
    reporter: ProgressReporter | None = None,
) -> RebootCommandResult
```

行为说明：

- `ips` 和 `ip_file` 必须显式提供至少一个；两者都不提供时抛出 `ConfigurationError`，不会隐式使用默认 IP 文件。
- 与升级流程共用架构、身份、SN/机型/控制器、版本校验门禁，但**不解析升级包**，因为本命令不安装任何内容。
- 校验通过后才获取设备锁；每台设备只下发一次 `sudo reboot`，不重试、不自动再次重启。
- 在 `config.common.reboot_wait_s` 内等待 TCP 22、SSH、Studio 端口和 SDK 重新可达。
- 单台失败不阻止后续 IP；取消会停止后续设备。等待恢复期间取消时，重启命令可能已经下发，需要现场确认控制器状态。
- 返回 `RebootCommandResult`，其中每台设备对应一个 `DeviceRebootResult`。

最小调用：

```python
from xarm_upgrader import reboot_controllers

result = reboot_controllers(
    ips=["192.168.1.101"],
    config=config,
)
for device in result.devices:
    print(device.ip, device.attempted, device.ready, device.error_code)
```

### 4.3 `unlock_controllers()`

逐台检查设备锁；仅在显式确认后删除同一客户端的 `STALE` 锁。

```python
unlock_controllers(
    ips: Sequence[str] | str | None = None,
    *,
    ip_file: str | Path | None = None,
    config_path: str | Path = "upgrade_config.ini",
    project_root: str | Path | None = None,
    config: AppConfig | None = None,
    confirm: Callable[[LockRecord], bool] | None = None,
    cancellation: CancellationCheck | None = None,
    factory: DeviceFactory | None = None,
    reporter: ProgressReporter | None = None,
) -> UnlockCommandResult
```

行为说明：

- 与 `reboot_controllers()` 一样，必须显式提供 `ips` 或 `ip_file`；两者都没有时抛出 `ConfigurationError`。
- 删除前先执行架构、身份和版本校验；不解析升级包。
- 传入 `confirm` 时，对 `STALE` 锁调用 `confirm(record)`；只有返回真才尝试删除。不传 `confirm` 时只检查，不删除任何锁。
- `HELD`、`FOREIGN`、`UNREADABLE` 一律拒绝删除，结果中返回 `DEVICE_BUSY`。
- 删除前会重新检查锁记录；只有记录内容与检查时一致、仍属于本客户端的 `STALE` 锁才会删除。
- 单台失败不阻止后续 IP；取消会停止后续设备。
- 返回 `UnlockCommandResult`，其中每台设备对应一个 `DeviceUnlockResult`。

示例：让宿主界面或交互终端确认删除：

```python
from xarm_upgrader import unlock_controllers
from xarm_upgrader.domain.models.lock import LockRecord


def confirm(record: LockRecord) -> bool:
    answer = input(
        f"Remove stale lock pid={record.pid} task={record.task_id} "
        f"client={record.client_id} started_at={record.started_at}? "
        "Type 'remove': "
    )
    return answer.strip().lower() == "remove"


result = unlock_controllers(
    ips=["192.168.1.101"],
    config=config,
    confirm=confirm,
)
for device in result.devices:
    print(device.ip, device.lock_state, device.removed, device.message)
```

> 不要在没有操作员确认的情况下让回调固定返回 `True`。该接口用于清理遗留锁，不应作为并发绕过或自动删除锁的手段。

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

如果是命令行式宿主，需要与 CLI 相同的 Ctrl+C 语义，可以使用 `CancellationService`：

```python
from xarm_upgrader.application.cancellation_service import CancellationService

with CancellationService(token).install_sigint_handler():
    result = run_upgrade(ips=["192.168.1.101"], config=config, cancellation=token)
```

`install_sigint_handler()` 会恢复原处理器；它不会在处理器中抛 `KeyboardInterrupt`。服务或 GUI 宿主不要安装它，避免覆盖宿主自己的信号处理。

### 5.2 默认日志

不传 `reporter` 时，进度事件写入 Python 标准日志 logger `xarm_upgrader`，宿主用自己的 `logging` 配置接收即可：

```python
import logging

logging.basicConfig(level=logging.INFO)
```

需要静默运行时传入：

```python
from xarm_upgrader.progress import NULL_PROGRESS_REPORTER

result = run_upgrade(ips=["192.168.1.101"], config=config, reporter=NULL_PROGRESS_REPORTER)
```

### 5.3 使用内置文件日志

需要与 CLI 一致的滚动文件日志（`upgrade.log`）和控制台输出时，使用 `logging_run()`：

```python
from xarm_upgrader.infrastructure.logging import logging_run

with logging_run(config.common.log_dir) as run:
    result = run_upgrade(
        ips=["192.168.1.101"],
        config=config,
        reporter=run.reporter,
    )
```

`LoggingRun` 只管理自己附加的 handler，退出上下文时移除并恢复 logger 级别；不会替换宿主已有的 handler。`run.log_signal` 可用于把取消提示追加到日志文件。

### 5.4 接入宿主日志

如果已有宿主 logger，可以只替换输出目标：

```python
import logging

from xarm_upgrader.infrastructure.logging import LoggingProgressReporter

host_logger = logging.getLogger("host.xarm")
reporter = LoggingProgressReporter(logger=host_logger)
result = run_upgrade(
    ips=["192.168.1.101"],
    config=config,
    reporter=reporter,
)
```

也可以实现 `ProgressReporter` 协议（`for_device(ip, upgrade_module) -> ProgressLogger`）接管进度事件。协议定义见 `src/xarm_upgrader/progress.py`。

## 6. 结果模型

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

## 7. 异常与退出码

SDK 的预期错误分为两类：

1. **批次开始前抛出 `UpgradeAbort` 子类**：例如配置错误 `ConfigurationError`、本地资源错误 `ResourceValidationError`。此时不会进入设备升级流程。
2. **单台设备失败写入结果**：通过 `DeviceUpgradeResult.state`、`DeviceUpgradeResult.error_code` 或 `ModuleResult.error_code` 获取，不抛出到调用方。

如果宿主需要与 CLI 相同的退出码语义，可使用工具提供的映射函数：

```python
from xarm_upgrader.exit_codes import exit_code_for_batch, exit_code_for_error
from xarm_upgrader.domain.exceptions import UpgradeAbort

try:
    result = run_upgrade(ips=["192.168.1.101"], config=config)
except UpgradeAbort as exc:
    code = exit_code_for_error(exc)
else:
    code = exit_code_for_batch(result)
```

约定：成功为 `0`，一般失败/取消为 `1`，配置或本地资源错误为 `2`。`reboot_controllers()` 和 `unlock_controllers()` 不提供专用退出码函数，宿主可用 `0 if result.succeeded else 1` 表达成功/失败。

## 8. 目标与配置约定

- 使用 `config=load_config(...)` 时，配置加载会完成全部结构、键名、数值、路径和版本校验；非法值在任何设备 I/O 之前失败。
- 未传入 `config` 时，`run_upgrade()`、`reboot_controllers()` 和 `unlock_controllers()` 会按 `config_path`、`project_root` 自动加载配置。
- 配置文件内的包目录、烧写工具目录、日志目录和 IP 文件路径相对于项目根目录解析，并受路径逃逸保护。
- `common.items` 只控制模块启停，不能改变固定升级顺序：Firmware → Studio → Servo → End IO → Safe → PWR。
- 版本策略、跨 major 阻断、驱动烧写前置条件及配置字段详见 [CONFIGURATION.md](CONFIGURATION.md) 和 [MODULES.md](MODULES.md)。
- API 调用方不得通过替换工厂、直接调用升级器或修改内部状态绕过设备身份、架构、版本、包校验及设备锁。

## 9. 集成检查清单

接入到宿主系统前建议确认：

- [ ] 宿主已完成 `logging` 配置，或显式传入 `reporter`/`NULL_PROGRESS_REPORTER`。
- [ ] 已明确取消入口由谁调用 `CancellationToken.cancel()`，且宿主的 UI/服务不会直接强杀升级进程。
- [ ] 结果处理检查 `BatchResult.cancelled`、`DeviceUpgradeResult.state`、`error_code` 和 `ModuleResult.state`，不依赖 `message` 文本。
- [ ] 对 `run_upgrade()` 的配置和本地资源预检错误捕获 `UpgradeAbort`，但对单台设备失败按结果对象处理。
- [ ] 宿主不会同时对同一台控制器发起多个升级、重启或解锁调用；升级期间禁止其他工具操作该控制器。
- [ ] 需要删除 `STALE` 设备锁时，由宿主提供明确的交互确认逻辑，不自动确认。
- [ ] 在目标 Windows/Linux 环境和真实控制器上验证连接、权限、SDK 依赖及升级行为后再投入生产。
