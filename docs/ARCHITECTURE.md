# ARCHITECTURE.md — 总体架构

> 图示版（分层、代码组织、批次流程、状态机、时序、计划生成、CO0 复检）
> 见 [`PROJECT_MAP.md`](PROJECT_MAP.md)。静态视图（C4、依赖规则、组合根、
> 驱动烧写数据流、窄会话协议）见
> [`ARCHITECTURE_DIAGRAMS.md`](ARCHITECTURE_DIAGRAMS.md)。

## 1. 设计目标

- 以安全、可审计、可恢复为第一优先级。
- 同步执行；批次内设备串行，设备内模块串行，关节轴逐轴串行。
- 业务流程与 SSH、文件传输、串口协议、SDK 解耦。
- 所有升级动作先形成完整 `UpgradePlan`，通过前置校验后才允许执行。
- CLI 与 Python API 共用同一 Application 层。

## 2. 分层结构

```mermaid
flowchart TB
    CLI["CLI / Public API"]
    APP["Application"]
    DOM["Domain<br/>Policies / State / Models"]
    DEV["Device Adapters / Upgrade Modules"]
    INFRA["Infrastructure<br/>SSH / SDK / Serial / FS / Process / Logging"]

    CLI --- APP --- DOM --- DEV --- INFRA
```

### CLI Layer
`cli.py` 只解析参数、渲染结果、映射退出码；目标策略、日志生命周期、取消与具体操作调用集中在 `cli_runtime.py`，统一通过 `XarmUpgrader` 执行。不得包含升级业务逻辑。

### Public API
`upgrader.py` 的 `XarmUpgrader` 是唯一公开操作入口，持有配置、目标 IP 与日志/进度设置，并直接构造升级、重启、解锁与版本读取命令；CLI 与 Python 接入共用 `XarmUpgrader`。`results.py` 是公开 SDK 结果契约的唯一归属：所有操作结果模型、依赖值类型、状态/错误枚举与异常基类在这里统一导出，并从包根重导出；旧内部结果路径保留 re-export 兼容。`config/state.py` 的 `ConfigState` 统一管理配置快照与持久化，`config/targets.py` 的 `TargetPolicy`/`TargetSet` 统一目标规则，`infrastructure/logging/run_output.py` 的 `RunOutput` 统一输出生命周期。`operations.py` 保留诊断脚本与门面共享的 `build_batch_manager()` 与 `build_xarm_upgrader()` 组合点；设备工厂 seam 只在这些组合点注入，不进入 `XarmUpgrader` 公开构造接口。

### Application Layer
编排批次、单设备升级、前置检查、重启、复检、取消和结果汇总。

### Domain Layer
定义设备信息、版本、升级计划、状态、错误码和策略。不得依赖 Paramiko、pyserial 等基础设施库。

### Device Layer
封装 xArm 控制器能力（当前支持 XF1305/XI1305/XS1305 + DG1000）、SDK 调用、设备识别和设备端操作适配。

### Upgrade Modules
Firmware、Studio、Servo、End IO、Safe、PWR 六类独立升级器。

### Infrastructure
SSH/SFTP、命令执行、文件系统、进程、串口协议适配、日志和配置读取。

## 3. 目录结构

```text
xarm-upgrader/
├── README.md
├── AGENTS.md
├── pyproject.toml
├── upgrade.py
├── upgrade_config.ini
├── ips.txt
├── configs/
├── packages/
├── tools/
├── docs/
├── scripts/                  # 诊断与联调脚本（共用 probes/）
├── src/xarm_upgrader/
│   ├── __init__.py
│   ├── upgrader.py           # XarmUpgrader 唯一公开操作入口
│   ├── results.py            # 公开 SDK 结果契约（结果模型/状态/错误码）
│   ├── operations.py         # build_batch_manager / build_xarm_upgrader 组合点
│   ├── cli.py                # 参数解析、结果渲染、退出码映射
│   ├── cli_runtime.py        # CLI 入口策略：目标/日志/取消/操作调用
│   ├── exit_codes.py
│   ├── progress.py           # 跨层进度端口（不属于任何一层）
│   ├── application/
│   │   ├── batch_manager.py
│   │   ├── upgrade_orchestrator.py
│   │   ├── device_upgrade_runner.py
│   │   ├── preflight_service.py
│   │   ├── plan_assembler.py
│   │   ├── device_snapshot_reader.py
│   │   ├── co0_version_window.py
│   │   ├── current_versions_command.py
│   │   ├── reboot_command.py
│   │   ├── unlock_command.py
│   │   ├── reboot_service.py
│   │   ├── verification_service.py
│   │   ├── result_service.py
│   │   ├── failure_policy.py
│   │   ├── report_projection.py
│   │   ├── cancellation_service.py
│   │   ├── models.py
│   │   └── ports.py
│   ├── domain/
│   │   ├── models/
│   │   ├── enums/
│   │   ├── policies/         # architecture / boot / identity / ordering / version_policy
│   │   ├── ports.py
│   │   ├── cancellation.py
│   │   └── exceptions.py
│   ├── devices/
│   │   ├── device_factory.py
│   │   ├── lock.py
│   │   ├── xarm_controller/  # session / identity / architecture / version_reader
│   │   │                     # / studio_ws / verification_output
│   │   └── sdk/
│   ├── upgrades/
│   │   ├── base.py
│   │   ├── registry.py
│   │   ├── package_rules.py
│   │   ├── package_validation.py
│   │   ├── firmware/
│   │   ├── studio/
│   │   └── drivers/          # board.py 板号单表 + upgraders.py + flash_tool.py
│   │                         # + upgrader_base.py + package_rules.py
│   ├── infrastructure/
│   │   ├── ssh/
│   │   ├── network/
│   │   └── logging/          # 上下文/脱敏/日志生命周期/run_output
│   ├── config/
│   │   ├── loader.py / models.py / ips.py / store.py
│   │   ├── state.py          # ConfigState：配置快照与持久化 owner
│   │   └── targets.py        # TargetPolicy / TargetSet：目标规则
│   ├── probes/               # runner / report /（脚本共用）
│   └── utils/
└── tests/
    ├── unit/
    ├── integration/
    ├── hardware/
    ├── fixtures/
    └── mocks/
```

## 4. 固定升级顺序

```python
UPGRADE_ORDER = (
    "firmware",
    "studio",
    "servo",
    "end_io",
    "safe",
    "pwr",
)
```

配置中的 `items` 只能启用或禁用模块，不能改变顺序。所有启用模块完成后，控制器整机最多重启一次，再执行版本复检。

## 5. 关键领域模型

- `DeviceInfo`：IP、机械臂 SN、机械臂型号、控制器 SN、控制器型号、架构、SDK 连接信息。
- `Version`：原始版本字符串、解析后的 major/minor/patch（仅在格式确认后填充）。
- `UpgradeItem`：模块标识、当前版本、目标版本、包、计划状态；计划生成后冻结。
- `UpgradePlan`：设备信息、按固定顺序排列的模块计划、是否需要整机重启；
  同样冻结，执行结果由 `ModuleRun` / `ModuleResult` 另行记录。
- `UpgradeResult`：设备级状态、模块结果、版本前后值、耗时和错误信息。
- `InstallReport`：单个模块的安装步骤、退出码、错误码与远端输出尾部
  （`output_tail`，已脱敏、单行 500 字符，仅用于诊断：固件/Studio 最多保留
  20 行；驱动板按每块板最多保留 10 行，多关节时合并为 `10 × 板数` 行）。
- `UpgradeState`：设备级与模块级状态枚举。

所有版本对象必须保留 `raw` 原始值；不能因解析失败而丢失设备返回的原始版本信息。

## 6. 依赖方向与边界

- Domain 不得导入 Application、Infrastructure 或第三方 I/O 库。
- Upgrade 模块通过接口使用设备端能力，不得直接散落 SSH 命令。
- Application 负责流程，不实现私有协议细节。
- 设备能力通过 `domain/ports.py` 的窄协议组合；预检、复检、重启分别依赖
  `PreflightSession`、`VersionReadSession`、`RebootableSession`，不要求完整会话。
- 预期中止（`UpgradeError` 或 `UpgradeCancelled`）统一由
  `application/failure_policy.py` 的 `device_state_for_failure()` 映射为设备
  状态。取消优先，任何阶段都映射为 `STOPPED`；调用方不按 `except` 顺序
  判断结果。日志级别同样集中：阶段/模块失败记 WARNING，默认级别下唯一的
  ERROR 是批次层输出的设备级最终失败结果。
- 单设备阶段的 abort 统一经过 `UpgradeOrchestrator._phase()` →
  `_fail()` → `_raise_result()`；阶段体只做设备操作，未计划 / 未开始 /
  已运行 / 已复检四种模块结果投影由阶段传入，不再各自调用
  `failure_device()`。
- 包校验集中在 `upgrades/package_validation.py` 的 `PackageValidator`：
  `validate()` 只读本地资源，`resolve()` 在设备信息可用后解析唯一包；两者
  共用固件 / Studio 内容校验与 `upgrades.package_rules.sha256_of`。计划阶段
  把 `PackageInspection` 写进 `Package`，Studio 安装器优先复用它，避免再次
  扫描同一个归档。
- 版本读取的范围（`items`）与严格策略由
  `devices/xarm_controller/version_reader.py` 拥有：`read(strict=True)` 在
  复检模式下把任何 warning 升级为 `DeviceReadError`。会话的
  `read_versions()` / `read_strict_versions()` 只是两个委托，不再各自实现
  严格判定；同一读取失败不会因入口不同而映射成不同错误码。
- 架构门禁只有 `devices/xarm_controller/architecture.py::read_architecture`
  一份实现：会话只负责执行 `uname -m` 并把 stdout/退出码包成
  `run_command`，解析与 18330 交叉校验都在该函数内完成，统一抛
  `ArchitectureMismatchError`。
- Studio WebSocket 协议（握手、掩码帧、分片、ping/pong、`get_studio_info`
  解析）集中在 `devices/xarm_controller/studio_ws.py`；`version_reader.py`
  只保留读取范围、警告升级与严格策略。
- 驱动板号身份集中在 `upgrades/drivers/board.py::BOARD_SPECS`（板号 →
  模块 → 远端 BIN → 是否需要 IO 版本）。`flash_tool.py` 与四个驱动升级器
  都读这张表，不再各写一份映射；四个升级器合并在
  `upgrades/drivers/upgraders.py`。
- 诊断脚本共用 `probes/runner.py` 与 `probes/report.py`：
  `Step` / `run_step` / `close_session` / `read_boot_id` 以及
  `plan_summary` / `batch_summary` / `versions_dict` / `version_text`
  只维护一份。脚本保留自己的报告外壳、人类可读输出、退出码和探测流程；
  需要不同报告形状时用关键字参数表达，不再复制第二份投影。会话工厂统一
  使用 `application.ports.DeviceFactory`，不再各自声明 `SessionFactory`。
- `operations.build_batch_manager()` 是升级批次唯一的生产组合根；诊断脚本复用
  同一份装配，只替换 `factory`（例如包一层只读代理），不复制
  `PreflightService` / `DeviceUpgradeRunner` 的组合。主动重启、解锁与版本读取
  由 `XarmUpgrader` 直接组合对应命令，不再经 `operations.py` 转发。
- 设备工厂 seam 只在组合点暴露：生产调用使用无参 `XarmUpgrader` 构造器，诊断
  脚本与测试通过 `operations.build_xarm_upgrader(..., factory=...)` 注入
  替代适配器，不 patch 模块级名称，也不扩展公开 `XarmUpgrader` 构造接口。
- 配置状态与持久化集中在 `config/state.py::ConfigState`：配置文件写入直接返回
  写后校验过的 `AppConfig` 快照，不再由调用方二次加载；`load_config_text()`
  产生的内联配置标记为不可持久化，文件读写方法明确拒绝。
- 目标优先级、空参数回退、默认 IP 文件与 CLI 显式目标检查集中在
  `config/targets.py::TargetPolicy` / `TargetSet`；`cli.py` 与 `XarmUpgrader`
  不再各自维护一套规则。
- 输出生命周期统一由 `infrastructure/logging/run_output.py::RunOutput` 管理，
  隐藏 `logging.Logger`、`ProgressReporter`、日志目录与 `None` 适配；
  `cli_runtime.py` 与 `XarmUpgrader` 共用同一个 owner，避免重复打开
  `logging_run()`。
- CLI 的共享入口策略（目标解析、输出生命周期、SIGINT 取消、`XarmUpgrader`
  调用）集中在 `cli_runtime.py`；`cli.py` 只保留参数解析、结果渲染和退出码映射，
  `--check` 也只走同一份目标策略与本地预检。
- Infrastructure 实现接口，不决定业务升级顺序。
- 进度日志通过包根 `progress.py` 的 `ProgressReporter` 端口注入：
  Application / Device / Upgrade 层只调用 `for_device(ip, module)`，不直接
  导入 `infrastructure.logging`。该模块是跨层共享模块（与 `exit_codes.py`
  同级），设备与升级模块不再反向依赖 `application`。生产组合根
  `operations.py` 注入 `LoggingProgressReporter`；测试可注入收集器或
  `NULL_PROGRESS_REPORTER`。默认 `DEFAULT_PROGRESS_REPORTER` 只保留一个
  惰性委托，日志适配器实现只在 Infrastructure 维护一份。
- 主链路（批次、设备、阶段、模块、复检）以 `ProgressEvent` 表达结构化
  字段，文本由 `ProgressRenderer` 统一生成；测试断言事件字段而不是日志
  散文。未来 JSON 审计只需替换 renderer，不改调用点。
- Studio 的远端布局与关键文件清单集中在 `upgrades/studio/layout.py`；
  安装器只暴露 `install()` 与复检后的 `after_verification()` 两个事务边界，
  `StudioUpgrader` 只负责转交。Studio 服务进程的停止、启动、恢复轮询与稳定
  结果状态集中在 `upgrades/studio/service.py::StudioService`；安装事务安装前
  调用其 `stop()`，安装成功后立即调用
  `restart(expected_version=目标版本)` 重启服务并核对版本：版本一致时清理
  `software-bak` 后继续后续模块，版本不一致以
  `STUDIO_UPDATE_VERIFICATION_FAILED` 停止当前设备并保留备份，启动类失败只记
  warning 继续；`after_verification()` 保留为最终复检通过后的幂等兜底。诊断
  脚本仍通过 `studio` 包导出的 seam 调用 `restart()`；`start()` 提供只检查
  启动脚本、启动进程并轮询版本可读的恢复路径，不停止现有进程、不比较版本、
  不重启控制器，对应脚本参数 `--start-only`。安装脚本与关键文件
  清单的一致性由单元测试固定。
- Studio 结果在 seam 上携带稳定状态：`StudioRestartResult` 提供
  `succeeded` / `failure_step` / `error_code` / `reason`，步骤列表只作进度
  明细；`InstallStep` 也保留失败步骤的 `error_code`。预检与安装共用
  `upgrades/studio/package.py::validate_package_version`，安装器直接消费
  `Package.inspection` 中的 Studio 元数据，不重新扫描包。
- 固件与 Studio 的 x86_64 开机启动脚本部署共用
  `upgrades/boot_script.py::deploy_boot_script`：临时上传、root 属主、`0744`
  权限与失败清理集中一份实现，脚本正文与目标路径仍由各自模块提供。
- 日志 handler 的生命周期由 `RunOutput` 持有：只有日志目录模式会打开
  `logging_run()` 并只附加/移除本次运行的 handler，不替换其它 handler，
  也不修改 `propagate`。`cli_runtime.py` 打开一次输出生命周期并把 reporter
  传给 `XarmUpgrader(log=...)`；库调用方可通过 `log=` 传入
  `logging.Logger`、`ProgressReporter` 或日志目录，由 `RunOutput` 统一适配。
  日志目录模式按批次生成 `batch_<时间戳>_summary.log` 汇总日志，并按设备 IP
  生成独立 `<ip>.log` 明细日志：汇总日志保留批次级记录与设备计划/最终结果，
  明细日志保留该设备全部进度；两者均脱敏并轮转。
  Ctrl+C 的即时提示走 `OutputSession.log_signal()`：直接追加本次批次汇总日志、
  不获取 logging 锁；批次结束由 `BatchManager` 记录 `batch.cancelled` 作为最终终止审计。
- CLI/API 不得绕过 `UpgradeOrchestrator` 直接调用某个升级器。

## 7. 设备端锁与互斥

升级开始前尝试获取设备端锁（`/run/xarm_upgrade.lock`），锁中记录 PID、启动时间、客户端标识和升级任务 ID。锁存在时必须检查持有进程及任务状态；不得仅因锁文件存在就直接删除。锁通过 SFTP 写入 `/tmp` 暂存文件，再用 shell noclobber 原子创建，避免检查与写入之间的竞态覆盖。

重启前释放锁失败会在日志和设备结果中记录 WARNING；会话保留待释放记录，设备重连成功后自动重试删除。仍无法删除时锁可能留在设备上，需人工检查后处理。

`--unlock` / `XarmUpgrader.unlock()` 用于检查设备锁；CLI 发现 `STALE` 锁时要求操作员输入 `remove`，API 通过 `confirm(record) -> bool` 回调确认。只有确认且锁为同一客户端的 `STALE` 记录、检查后内容未变化时才会删除，`HELD`、`FOREIGN`、`UNREADABLE` 一律拒绝。删除前同样执行架构、身份和版本校验，不解析升级包。

该锁只能约束遵守同一锁协议的工具，不能保证阻止第三方程序或人工直接访问串口。应同时在 README 和运行日志中明确“升级期间禁止其他工具操作”。

## 8. 状态持久化

批次结果与日志记录审计与故障诊断所需信息。重跑时必须重新连接设备、重新读取 SN/型号/架构/当前版本并重新生成计划；不得仅凭历史状态跳过前置校验或认定设备已升级成功。

## 9. 重启策略

- 仅当所有启用模块都执行成功或正常跳过，且至少一个模块实际安装成功时，才进行一次控制器整机重启。
- 调用方显式指定 `skip_controller_reboot=True`（硬件诊断脚本参数 `--skip-controller-reboot`）时跳过这次整机重启，但仍执行取消边界检查、最终版本复检与复检后清理；默认不跳过。
- 全部模块均为正常跳过时，不重启，结果为 `NO_UPGRADE_REQUIRED`。
- 任一模块失败、设备被阻断或收到取消请求时，不执行控制器整机重启。
- MCU 单板通过 `M` 指令重启不计入控制器整机重启次数。
- 重启等待与重连：`RebootService` 在 `reboot_wait_s` 内轮询 TCP 22 → SSH `true` → 18333 → SDK `connect()`，全部可达后才进入 `VERIFYING`。
- Studio 备份目录 `/home/uf/.UFACTORY/xarm/software-bak` 在安装成功后重启
  Studio 服务并确认版本等于目标版本时立即清理；启动失败、版本不一致或即时
  清理失败时备份保留，最终 `VERIFYING` 通过后由 `after_verification()` 幂等
  重试清理。备份前固定按旧生产工具顺序执行 `chown -R uf:uf software` →
  `rm -rf software-bak` → `mv software software-bak`，不做残留检测或条件
  删除；验证通过后清理本轮备份，失败路径保留本轮备份。
- 用户主动重启是独立命令 `--reboot`：先完成与预检相同的架构/身份/版本校验，
  再获取设备锁并下发唯一一次 `sudo reboot`，不重试、不自动再来一次；不解析
  升级包（本命令不安装任何内容）。实现见 `application/reboot_command.py`。
