# DEVELOPMENT.md — Python 开发规范

## 1. 技术基线

- Python 3.10+（最终版本以客户部署环境为准）。
- 推荐：`dataclasses`、`enum`、`pathlib`、`configparser`、`logging`。
- SSH/SFTP：Paramiko（或经评估的等价库）。
- 串口：pyserial；若串口协议实际运行在控制器端，则 Python 客户端通过 SSH 调用控制器端烧写工具，不得误将 PC 本地串口当作目标串口。
- 测试：pytest。
- 质量工具：Ruff、mypy 或 pyright。
- SDK：使用项目确认版本的官方 xArm Python SDK，并通过适配器封装。

不要为了本项目引入 Web 框架、任务队列、数据库或异步运行时。

## 2. 代码风格

- 类型注解覆盖所有公共函数、方法和重要数据结构。
- **注释与文档字符串使用中文**：模块/函数 docstring、行内注释、测试用例说明均用中文。异常消息、日志键名、协议常量和机器可读标识符保持英文，便于自动化匹配与检索。
- 函数保持单一职责；编排逻辑与协议逻辑分离。
- 使用 `pathlib.Path` 处理路径。
- 禁止裸 `except:`；捕获具体异常并保留异常链。
- 禁止通过 `print()` 输出业务日志；CLI 展示层除外。
- 不使用隐式全局可变状态。
- 常量集中定义；禁止在多个模块重复维护升级顺序、串口映射和版本规则。
- 外部输入必须校验；错误信息需包含操作上下文但不得包含密码、Token 或私钥。

## 3. 命名

- 模块、函数、变量：`snake_case`。
- 类：`PascalCase`。
- 常量：`UPPER_SNAKE_CASE`。
- Enum 成员：`UPPER_SNAKE_CASE`。
- 领域名词优先使用完整名称，避免无意义缩写。

## 4. 错误处理

预期终止以 `UpgradeAbort` 为共同基类，分成两个**互不继承**的分支：

- `UpgradeError`：设备或环境失败，至少区分：
  - `ConfigurationError`
  - `ResourceValidationError`
  - `ConnectionError`
  - `DeviceIdentityError`
  - `VersionPolicyError`
  - `PackageResolutionError`
  - `RemoteCommandError`
  - `TransferError`
  - `FlashProtocolError`
  - `VerificationError`
  - `DeviceBusyError`
- `UpgradeCancelled`：操作员在安全边界取消，**不是** `UpgradeError`。

取消与失败刻意做成兄弟类：任何 `except UpgradeError` 都不会按捕获顺序把
Ctrl+C 误判为设备失败。需要同时处理两者时捕获 `UpgradeAbort`。

异常应携带稳定错误码、阶段、可读说明和可选原始异常。不要用异常文本作为程序分支条件。

## 5. 超时与重试

- 每个 SSH 连接、命令、文件传输和版本读取操作必须有超时。
- 连接、查询、非破坏性命令可按配置有限重试。
- 固件包安装、驱动烧写属于破坏性操作，默认不自动重试。
- 初版 `flash_retry = 0`。只有硬件团队验证了失败恢复边界、Boot 状态识别和重复烧写安全性后，才允许开放传输重试。
- 重试必须记录次数、原因和等待时间。

## 6. 同步执行

初版不使用 asyncio 或线程池。批次设备、模块和关节轴均串行执行。未来若要并发，必须单独完成资源冲突、串口互斥、控制器负载和故障隔离评审。

## 7. 安全要求

- 不记录密码、私钥、访问令牌或完整认证配置。
- 不在命令行参数、日志或异常中暴露凭证。
- 包文件必须检查路径、大小和 SHA256（若 manifest 提供）。
- 防止路径穿越、危险解包路径和覆盖非目标目录。
- 远程命令使用参数化/安全转义方式，避免拼接未经校验的输入。
- 设备端锁必须安全检查，不能无条件删除。
- 任何设备身份、架构、版本或包匹配不确定时，默认阻断。

## 9. 进度日志

`python -m xarm_upgrader ...` 默认同时输出到控制台（stderr）和
`<log_dir>/upgrade.log`，格式沿用
`[时间] [级别] [IP] [模块] 内容`。控制台用于观察当前进度，文件用于审计。

日志 handler 由 `infrastructure.logging.logging_run()` 返回的 `LoggingRun`
句柄持有：进入时附加本次运行的文件/控制台 handler，退出时只移除并关闭
自己附加的 handler，并恢复 logger / paramiko 级别。它不替换其它 handler，
也不修改 `propagate`。库调用方可用 `run_upgrade(..., reporter=...)` 注入
自己的 `ProgressReporter`；测试使用 `RecordingProgressReporter` 即可，无需
保存和恢复全局日志状态。

必须覆盖的步骤（INFO；阶段或模块失败、取消与计划警告用 WARNING；
默认级别下唯一的 ERROR 是批次层输出的设备级最终失败结果）：

1. 批次开始：设备数量与配置路径；
2. 每台设备：`device i/N: connecting and building the plan`；
3. 预检：连接、架构、身份（SN/机型/控制器/轴数）、六类版本读取、选包；
4. 计划摘要：每个模块 `当前->目标` 或 `(skip)`、`requires_reboot`，每个
   READY 模块实际选中的包路径/大小/SHA256（`package selected: ...`），以及
   `plan.notes`（`plan note: ...`）；
5. 加锁：获取前/获取成功/设备忙；
6. 逐模块：`module i/N: installing ...`、`installed in ...s`、失败/取消；
   模块结束后记录设备端脚本输出的最后 20 行（`device output (last N ...)`
   与 `  | ...`），空行忽略；同时逐条记录 `InstallReport.steps`
   （name / exit_status / succeeded / message）、`failure_step` 与 warnings；
7. 长操作：上传包大小与耗时、Studio 停进程/备份/安装/校验/回滚、
   驱动板 `flashing board N` 与逐板耗时；
8. 重启：下发命令、等待重连、就绪耗时；失败时记录
   `ReconnectReport.attempts` 与 `failed_probe`；
9. 复检：逐模块 `verified` / `unchanged` / 失败原因；
10. 清理与批次汇总。

设备端输出尾部（固件远端日志、`flash.py` 的 YMODEM/JointUpgrade 等）保存在
`InstallReport.output_tail` / `ModuleResult.output_tail`，由
`DeviceUpgradeRunner` 统一逐行写入日志。它只用于诊断，不参与成功判定；
写入前按脱敏规则处理，并限制为最后 20 行、单行 500 字符。

失败日志采用“阶段 WARNING + 一条设备 ERROR”：

- 预检、加锁、模块、重启、复检、驱动烧写、回滚等阶段失败都记 WARNING，
  并保留错误码与原因；
- 只有 `BatchManager` 根据最终 `DeviceUpgradeResult` 输出一条 ERROR，
  避免同一次失败在控制台出现多条 ERROR；
- 操作员取消全程记 WARNING（设备状态为 `STOPPED`），不是设备故障。

日志不得包含密码、Token、私钥或完整远端命令；IP、板号、版本、包大小与
耗时可以记录。新增步骤时使用已注入的
`ProgressReporter.for_device(ip, module)`，不要直接导入 `progress_logger`
或用 `print()` 绕过日志体系；只有组合根（`api.py`、脚本入口）选择具体
`ProgressReporter` 实现。

主链路的新日志应优先用 `ProgressEvent` + `emit()`：把 `stage`、`item`、
`index/total`、`duration_s`、`attempts`、`error_code` 等作为字段传入，
文本由 `TextProgressRenderer` 统一生成。测试用
`RecordingProgressReporter.events` 断言字段，避免绑定英文措辞；只有
installer 内部的叙述性日志继续使用 `info()` / `warning()`。

## 10. 工程质量门禁

提交前执行：

```bash
ruff check .
ruff format --check .
mypy src/
python -B -m pytest -q
```

所有新增功能必须有单元测试；涉及 SSH、升级脚本、串口协议的功能必须有集成测试或可重复的协议模拟测试。

## 11. 避免 `__pycache__` 污染

`__pycache__` 是 CPython 自动生成的字节码缓存，`.gitignore` 只能阻止提交，
不能阻止生成。本项目做了两层处理：

- `upgrade.py` 在导入项目包之前设置 `sys.dont_write_bytecode = True`；
- `src/xarm_upgrader/__init__.py` 在导入子模块之前做同样设置，覆盖
  `python -m xarm_upgrader`；
- 根目录 `conftest.py` 在 pytest 收集测试前做同样的设置。

因此正常运行 `python upgrade.py` 不会在源码树中生成 `__pycache__`；
`pytest` 和 `python -m xarm_upgrader` 通常最多剩余一个入口文件自身的
缓存目录（根目录 `conftest` 或包 `__init__`），不会再在每个包目录各生成
一个。若要求完全为零，使用 `-B`：

```bash
python -B -m pytest -q
python -B -m xarm_upgrader ...
```

其它入口（`python -m xarm_upgrader`、`python scripts/*.py`）如也不希望
生成，可使用：

```powershell
# PowerShell：当前终端会话
$env:PYTHONDONTWRITEBYTECODE = "1"
python scripts/hardware_preflight_co0.py ...
```

```bash
# bash
export PYTHONDONTWRITEBYTECODE=1
python -m xarm_upgrader ...
```

或直接给解释器加 `-B`：

```bash
python -B -m xarm_upgrader ...
python -B scripts/hardware_preflight_co0.py ...
```

清理已有缓存：

```powershell
# PowerShell
Get-ChildItem -Recurse -Directory -Filter __pycache__ |
    Remove-Item -Recurse -Force
```

```bash
# bash
find . -type d -name __pycache__ -prune -exec rm -rf {} +
```

不要用 `sitecustomize.py` 解决此问题：`python script.py` 执行时，脚本目录在
`site` 初始化之后才进入 `sys.path`，根目录的 `sitecustomize.py` 不会被自动
导入，容易造成“看起来生效、实际没生效”的误判。

