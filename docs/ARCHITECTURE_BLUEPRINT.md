# 架构蓝图（Project Architecture Blueprint）

> 生成日期：2026-12-14  
> 分析对象：`D:\python\xarm-batch-upgrader`（HEAD `7cccdff`）  
> 生成方式：`architecture-blueprint-generator`，按仓库现有代码与文档交叉核对。  
> 本文是**现状说明**，不是目标设计；与 `docs/ARCHITECTURE.md`、
> `docs/PROJECT_MAP.md`、`docs/ARCHITECTURE_DIAGRAMS.md` 配合阅读。
> 架构变更时请同步更新本文件。

## 1. 架构检测与分析

### 1.1 技术栈

| 维度 | 结论 | 依据 |
|---|---|---|
| 主语言 | Python 3.10+ | `pyproject.toml` `requires-python = ">=3.10"` |
| 包布局 | src-layout，setuptools | `src/xarm_upgrader/`、`[tool.setuptools.packages.find]` |
| 运行时依赖 | **零依赖** | `dependencies = []` |
| 设备额外依赖 | paramiko、pyserial、xarm-python-sdk | `[project.optional-dependencies].device` |
| 开发工具 | pytest、ruff、mypy | `[project.optional-dependencies].dev` |
| 入口 | 控制台脚本、`upgrade.py`、`python -m xarm_upgrader` | `[project.scripts]`、`__main__.py` |
| 并发模型 | 同步、严格串行 | 代码中无线程 / asyncio / 任务队列 |
| 持久化 | 无数据库；审计依赖日志与结构化结果 | 无 ORM、无状态文件 |
| 部署形态 | 操作员 PC 上的命令行工具 / 可导入 SDK | README、`examples/library_usage.py` |

### 1.2 架构风格判定

**分层架构（Layered）+ 端口与适配器（Ports & Adapters）+ 显式组合根**。

- 分层：入口 → Application → Domain ← Device/Upgrade → Infrastructure；
- 端口：`domain/ports.py` 与 `progress.py` 定义协议，具体实现由注入决定；
- 组合根：`api.build_batch_manager()` 是唯一生产装配点；
- 不是微服务、不是事件驱动、不是插件运行时；进程内同步调用。

## 2. 架构总览

### 2.1 一句话架构

> CLI/API 解析目标 → 应用层逐台编排 → 领域层做校验与状态判定 →
> 设备/升级适配器执行 SSH/SDK/烧写 → 基础设施提供传输、日志等能力。

### 2.2 设计目标（来自 `docs/ARCHITECTURE.md §1`）

1. 安全、可审计、可恢复优先于吞吐和功能丰富度；
2. 先计划、后写入：完整 `UpgradePlan` 通过校验后才允许写设备；
3. 批次、模块、关节轴全部串行；
4. 业务流程与 SSH/SFTP、串口、SDK 解耦；
5. CLI 与 Python API 共用同一 Application 层。

### 2.3 架构边界如何落实

| 边界 | 落实方式 |
|---|---|
| 入口不写业务 | `cli.py` 只解析参数、打印、映射退出码 |
| Application 不碰协议 | 只依赖 `domain/ports.py` 的窄协议，不导入 paramiko/pyserial |
| Domain 不碰 I/O | 扫描确认 `domain/` 没有跨层导入；只有模型、策略、枚举、异常 |
| 设备细节集中 | `devices/xarm_controller/session.py` 是 SSH/SDK/锁的唯一适配点 |
| 升级动作统一 | 所有模块实现 `BaseUpgrader.install()`，由 registry 固定顺序 |
| 日志可替换 | 跨层 `progress.py` 端口；生产注入 `LoggingProgressReporter` |

## 3. 架构可视化

### 3.1 系统上下文（C4 Level 1 近似）

```mermaid
flowchart LR
    OP["操作员 / 宿主项目"] --> CLI["CLI<br/>upgrade.py / xarm-upgrader"]
    OP --> API["Python API<br/>run_upgrade / reboot_controllers"]
    CLI --> APP["Application 层"]
    API --> APP
    APP --> DEV["设备适配器<br/>SSH / SDK / WebSocket"]
    DEV --> CTRL["xArm 控制器 + 机械臂<br/>DG1000 / 1305 系列"]
    APP --> PKG["本地 packages/ 与 tools/"]
    APP --> LOG["log/upgrade.log<br/>轮转 + 脱敏"]
    SCRIPTS["scripts/hardware_*.py<br/>实机诊断"] --> API
    SCRIPTS --> DEV
```

### 3.2 分层与组件（C4 Level 2 近似）

```mermaid
flowchart TB
    subgraph ENTRY["入口层"]
        CLI["cli.py<br/>参数 / 打印 / 退出码"]
        API["api.py<br/>组合根 + 库入口"]
        CFG["config/<br/>严格 INI 加载"]
        EXIT["exit_codes.py"]
    end

    subgraph APP["Application 层"]
        BM["BatchManager<br/>批次串行 / 失败隔离"]
        OR["UpgradeOrchestrator<br/>单设备阶段状态机"]
        PRE["PreflightService<br/>本地校验 + 计划"]
        SNAP["DeviceSnapshotReader"]
        PLAN["PlanAssembler"]
        RUN["DeviceUpgradeRunner<br/>固定顺序执行模块"]
        REB["RebootService"]
        VER["VerificationService"]
        RES["ResultService / failure_policy"]
        CAN["CancellationService"]
        RC["RebootCommand"]
    end

    subgraph DOMAIN["Domain 层"]
        MODELS["models/<br/>Device / Version / Plan / Result"]
        POL["policies/<br/>identity / architecture / boot<br/>version / ordering"]
        ENUMS["enums/ + exceptions.py"]
        PORTS["ports.py<br/>窄协议"]
    end

    subgraph DEVICE["设备与升级层"]
        FAC["XArmControllerFactory"]
        SESS["XArmControllerSession"]
        SDK["XArmSdkAdapter"]
        LOCK["UpgradeLock"]
        UPG["六类 Upgrader + Installer"]
        FLASH["ControllerFlashTool"]
    end

    subgraph INFRA["Infrastructure 层"]
        SSH["SSH / SFTP / 命令执行"]
        NET["网络重连探测"]
        LOGG["日志 / 脱敏 / 上下文"]
        SER["crc16（保留，未接线）"]
    end

    PROG["progress.py<br/>跨层进度端口"]

    CLI --> API
    CLI --> CFG
    API --> BM
    API --> RC
    API --> FAC
    BM --> OR
    BM --> FAC
    OR --> PRE
    OR --> RUN
    OR --> REB
    OR --> VER
    PRE --> SNAP
    PRE --> PLAN
    RUN --> UPG
    RC --> SESS
    FAC --> SESS
    SESS --> SDK
    SESS --> LOCK
    SESS --> SSH
    UPG --> FLASH
    UPG --> SESS
    INFRA -.实现.-> PORTS
    APP -.依赖.-> PORTS
    DEVICE -.依赖.-> PORTS
    UPG -.依赖.-> PROG
    APP -.依赖.-> PROG
    DEVICE -.依赖.-> PROG
    SSH -.依赖.-> PROG
```

### 3.3 允许的依赖方向

```mermaid
flowchart LR
    ENTRY["入口层<br/>cli / api / config / exit_codes"] --> APP["Application"]
    APP --> DOMAIN["Domain"]
    DEVICE["Devices / Upgrades"] --> DOMAIN
    DEVICE --> INFRA["Infrastructure"]
    INFRA --> DOMAIN
    APP --> SHARED["跨层模块<br/>progress / config / exit_codes"]
    DEVICE --> SHARED
    INFRA --> SHARED
```

代码扫描结果（`ast` 静态检查）：

| 源层 | 允许指向 | 实测 |
|---|---|---|
| `domain` | 仅自身 | ✅ 无跨层导入 |
| `application` | `domain`、`config`、`utils`、`progress` | ✅ 另有 3 处指向 `upgrades`（见 §5.3） |
| `devices` | `domain`、`config`、`infrastructure`、`progress` | ✅ |
| `upgrades` | `domain`、`infrastructure`（仅工具函数）、`progress` | ✅ 见 §5.4 |
| `infrastructure` | `domain`（异常/模型） | ✅ |
| 根模块 `cli/api` | 全部 | ✅ 组合根职责 |

### 3.4 单设备执行时序

```mermaid
sequenceDiagram
    autonumber
    participant B as BatchManager
    participant O as UpgradeOrchestrator
    participant P as PreflightService
    participant R as DeviceUpgradeRunner
    participant S as DeviceSession
    participant RB as RebootService
    participant V as VerificationService

    B->>S: factory.open(ip)（未连接）
    B->>O: upgrade_device(session, request)
    O->>P: build_plan(session, request)
    P->>S: connect / read_architecture / read_identity
    P->>S: read_versions（按启用模块）
    P-->>O: UpgradePlan（冻结）
    alt 全部 SKIPPED
        O-->>B: NO_UPGRADE_REQUIRED（不取锁、不重启）
    else 至少一个 READY
        O->>O: 写前取消检查
        O->>S: acquire_upgrade_lock()
        O->>R: run(session, request, plan)
        R->>S: 逐模块 install()
        alt 模块失败或取消
            O-->>B: FAILED / STOPPED（不重启）
        else 全部成功
            O->>RB: reboot_once_and_wait()
            RB->>S: reboot + wait_until_ready()
            O->>V: verify(plan, output_control)
            V->>S: read_versions / read_strict_versions
            O->>R: cleanup_after_verification()
            O-->>B: SUCCESS
        end
    end
    B->>S: finally: close()（释放锁）
```

### 3.5 计划生成与写门禁

```mermaid
flowchart TD
    START["连接设备"] --> ARCH["架构校验：仅 aarch64"]
    ARCH --> ID["身份：SN / 机型 / 控制器型号"]
    ID --> VER["读取启用模块版本"]
    VER --> EACH{"逐模块"}
    EACH -->|当前==目标| SKIP["SKIPPED"]
    EACH -->|major 不同| BLOCK["BLOCKED"]
    EACH -->|唯一包缺失/多个| BLOCK
    EACH -->|恰好一个包| READY["READY"]
    SKIP --> REQ{"存在 READY?"}
    READY --> REQ
    REQ -->|否| NO["NO_UPGRADE_REQUIRED<br/>requires_reboot=False"]
    REQ -->|是| YES["requires_reboot=True<br/>进入写阶段"]
    YES --> LOCK["获取设备锁"]
    LOCK --> RUN["按固定顺序安装"]
    RUN --> REBOOT["全部成功后最多重启一次"]
    REBOOT --> VERIFY["复检六类版本"]
```

## 4. 核心架构组件

### 4.1 入口层

| 组件 | 职责 | 关键约束 |
|---|---|---|
| `cli.py` | argparse、模式互斥（`--check` / `--reboot`）、打印、退出码 | 不包含升级业务逻辑；`--reboot` 必须显式目标 |
| `api.py` | `run_upgrade()`、`reboot_controllers()`、`build_batch_manager()` | 唯一生产组合根；不配置全局日志 |
| `config/loader.py` | 严格解析 INI，未知/重复/非法键直接失败 | 拒绝 `password` 等敏感键；`preflight_co0` 默认关闭 |
| `exit_codes.py` | `0/1/2` 聚合语义 | 批次级而不是设备级；不设“跳过”退出码 |
| `progress.py` | 跨层进度端口与文本 renderer | 位于包根，避免任何一层反向依赖 application |

### 4.2 Application 层

| 组件 | 职责 | 不负责 |
|---|---|---|
| `BatchManager` | 逐台串行、会话生命周期、失败隔离、取消传播、批次汇总 | 单台设备内部流程 |
| `UpgradeOrchestrator` | 单设备六阶段状态机与唯一失败出口 | 批次循环、协议细节 |
| `PreflightService` | 兼容 facade：本地资源校验 + 设备计划 | 具体读取/解析实现 |
| `DeviceSnapshotReader` | 连接、架构、身份、版本快照（含 CO0 预检例外） | 计划判定 |
| `PlanAssembler` | 按固定顺序判定 SKIP/READY/BLOCK、解析唯一包 | 写设备 |
| `DeviceUpgradeRunner` | 按计划顺序执行模块；失败即停 | 取锁、重启、读版本 |
| `RebootService` | 一次 `sudo reboot` + 就绪等待 | 重试、设备状态判定 |
| `VerificationService` | 重启后复检六类版本；CO0 兜底 | 修补或回滚 |
| `ResultService` + `failure_policy` | 异常 → 设备状态 / 模块结果投影 | 设备 I/O |
| `CancellationService` | 协作式取消令牌 + SIGINT 处理器 | 强制中止远端烧写 |
| `RebootCommand` | 用户主动重启的独立应用服务 | 解析升级包 |

**Application 层的关键设计**：`_phase()` / `_fail()` / `_raise_result()` 构成
单一失败通道；阶段体只做设备操作，异常到结果的映射集中一处。

### 4.3 Domain 层

| 组件 | 内容 |
|---|---|
| `models/` | `DeviceInfo`、`DeviceVersions`、`Version`、`UpgradePlan`、`UpgradeItem`、`Package`、`InstallReport`、`BatchResult`、`DeviceUpgradeResult`、`ModuleResult` |
| `policies/identity.py` | SN 格式、机型前缀、支持矩阵 |
| `policies/architecture.py` | 架构解析与支持范围 |
| `policies/ordering.py` | `UPGRADE_ORDER` 与 `canonical_order()` |
| `policies/version_policy.py` | major 一致性、升级/降级判定 |
| `policies/boot.py` | Boot ID 相关判定 |
| `ports.py` | 窄协议：`PreflightSession`、`VersionReadSession`、`RebootableSession`、`DeviceSession` 等 |
| `exceptions.py` | `UpgradeAbort` → `UpgradeError` / `UpgradeCancelled` 兄弟类 |
| `cancellation.py` | `CancellationCheck` 只读视图 |

### 4.4 设备与升级层

| 组件 | 职责 |
|---|---|
| `XArmControllerFactory` | 每次 `open()` 新建未连接会话；生成 `client_id` / `task_id` / `lock_pid` |
| `XArmControllerSession` | SSH/SFTP/SDK/锁/重启的适配器，实现 `DeviceSession` |
| `identity.py` / `architecture.py` / `version_reader.py` | 身份、架构、版本读取的单一实现 |
| `studio_ws.py` | Studio WebSocket（握手、掩码、分片、`get_studio_info`） |
| `verification_output.py` | 复检 CO0 输出控制 |
| `UpgradeLock` | 设备端协作锁：判定、获取、释放；不自动清理残留 |
| `BaseUpgrader` | 六类模块的统一接口：`install()` + 可选清理 |
| `ControllerFlashTool` | 驱动板烧写（Boot/Ymodem/CRC16），`flash_retry=0` |
| `PackageValidator` | 本地资源校验 + 唯一包解析 |

### 4.5 Infrastructure 层

| 组件 | 职责 |
|---|---|
| `ssh/transport.py`、`paramiko_transport.py` | SSH/SFTP 传输，全部带超时 |
| `ssh/command.py` | 同步命令执行、sudo、输出尾部收集 |
| `ssh/credentials.py` | 两代固件固定密码集中处，不进入配置/日志 |
| `network/reconnect.py` | TCP/SSH/18333/SDK 就绪探测 |
| `logging/` | `logging_run` 生命周期、脱敏、设备上下文、信号安全追加 |
| `serial/crc16.py` | 已验证 CRC16，当前未接线（x86/串口扩展点） |

## 5. 分层与依赖规则

### 5.1 规则

1. Domain 不导入 Application、Devices、Upgrades、Infrastructure 或第三方 I/O；
2. Application 不直接实现 SSH/SDK；只依赖窄协议；
3. Devices/Upgrades 不依赖 Application（进度通过包根 `progress.py`）；
4. Infrastructure 实现接口，不决定业务顺序；
5. CLI/API 不得绕过 `UpgradeOrchestrator` 直接调用某个升级器。

### 5.2 依赖注入方式

全部构造器注入，无全局单例：

```python
# api.py（组合根，节选）
reporter = reporter or LoggingProgressReporter()
orchestrator = UpgradeOrchestrator(
    preflight=PreflightService(reporter=reporter),
    runner=DeviceUpgradeRunner(create_upgraders(reporter), reporter=reporter),
    reboot=RebootService(reporter=reporter),
    verification=VerificationService(reporter=reporter),
    results=results,
    reporter=reporter,
)
return BatchManager(factory or XArmControllerFactory(reporter=reporter), orchestrator, ...)
```

测试替换的是 `factory`、`reporter`、`clock`、`sleep`，而不是 monkeypatch 全局函数。

### 5.3 已存在的跨层耦合（有意保留）

`application` 有 3 处导入 `upgrades`：

| 位置 | 导入 | 原因 |
|---|---|---|
| `device_upgrade_runner.py` | `BaseUpgrader` | 执行统一接口 |
| `plan_assembler.py` | `PackageValidator` | 计划阶段解析唯一包 |
| `preflight_service.py` | `PackageValidator`、`LocalResourceReport` | facade 转交 |

这是**受控耦合**：包校验属于“计划/升级”共享能力。若未来继续膨胀，应把
`package_validation` 上移为独立的跨层模块，而不是让 Application 依赖整个
`upgrades` 包。

### 5.4 工具函数耦合

`upgrades` 导入 `infrastructure` 的 4 处都是**纯函数**：

```text
infrastructure/ssh/output.py        → collect_output_tail / OUTPUT_TAIL_LINES
infrastructure/logging/redaction.py → redact_text
```

它们不打开连接、不持有状态。若要做更严格的层隔离，可把这两个函数移到
`utils/` 或独立的 `diagnostics/`，当前不构成运行时风险。

## 6. 数据架构

### 6.1 模型风格

- 全部使用 `@dataclass(frozen=True, slots=True)`：不可变、值语义；
- 枚举使用 `str, Enum`，便于日志和 JSON 投影；
- 计划一旦生成即冻结；执行结果由 `ModuleRun` / `ModuleResult` 另行记录；
- 版本对象保留 `raw` 原始字符串，解析失败不丢信息。

### 6.2 核心模型关系

```mermaid
classDiagram
    class AppConfig
    class BatchRequest
    class DeviceInfo
    class Version
    class UpgradePlan
    class UpgradeItem
    class Package
    class InstallReport
    class BatchResult
    class DeviceUpgradeResult
    class ModuleResult

    BatchRequest --> AppConfig
    UpgradePlan --> DeviceInfo
    UpgradePlan --> UpgradeItem
    UpgradeItem --> Version
    UpgradeItem --> Package
    InstallReport --> Version : version_before
    BatchResult --> DeviceUpgradeResult
    DeviceUpgradeResult --> ModuleResult
    ModuleResult --> Version
```

### 6.3 数据流

```text
INI → AppConfig（加载即校验）
设备 → DeviceInfo + DeviceVersions（快照）
配置 + 快照 + 本地包 → UpgradePlan（固定顺序、唯一包）
执行 → InstallReport → ModuleRun → ModuleResult
批次 → BatchResult → CLI stdout / ProgressEvent 日志
```

### 6.4 投影与序列化

- `application/report_projection.py`：把 `InstallReport`、`UpgradePlan` 的
  诊断字段投影成稳定日志行；
- `probes/report.py`：把 `UpgradePlan`、`BatchResult`、`DeviceVersions`
  投影成诊断脚本的 JSON；
- 没有 ORM、缓存或数据库；跨运行状态不持久化，重跑必须重新读取设备。

## 7. 横切关注点

### 7.1 错误处理

```mermaid
flowchart TD
    ABORT["UpgradeAbort"] --> ERR["UpgradeError<br/>设备/环境失败"]
    ABORT --> CANC["UpgradeCancelled<br/>操作员取消"]
    ERR --> CFG["ConfigurationError / ResourceValidationError → 退出码 2"]
    ERR --> DEV["ConnectionError / Identity / Version / Package / ..."]
    CANC --> STOP["DeviceState.STOPPED"]
    ERR --> PHASE["device_state_for_failure(error, phase)"]
    PHASE --> BLOCK["BLOCKED：DEVICE_SETUP / PREFLIGHT 的非连接错误<br/>LOCK 的 DeviceBusyError"]
    PHASE --> FAIL["FAILED：MODULES / REBOOT / VERIFICATION 等"]
```

规则：

- 自动化只读 `error.code`，不解析异常文本；
- 每个异常带 `stage` 和可选 `cause`；
- 取消与失败是兄弟类，避免 `except UpgradeError` 误吞取消；
- 阶段失败记 WARNING；默认级别下唯一的 ERROR 是批次层的设备最终失败结果。

### 7.2 日志与可观测性

| 关注点 | 实现 |
|---|---|
| 端口 | `ProgressReporter.for_device(ip, module)` |
| 事件 | `ProgressEvent`（name/stage/item/index/total/duration/error_code/fields） |
| 文本 | `ProgressRenderer` 单一来源 |
| 生命周期 | `logging_run()` → `LoggingRun.close()`，只移除自己的 handler |
| 脱敏 | `RedactingFilter` / `RedactingFormatter` / `redact_text` |
| 上下文 | `[时间] [级别] [IP] [模块] 内容` |
| Ctrl+C | `LoggingRun.log_signal()` 直接追加文件，不取 logging 锁 |

### 7.3 取消

- `CancellationToken` 只翻标志；信号处理器不抛 `KeyboardInterrupt`；
- 检查点：批次入口、设备启动前、锁获取前、模块边界、重启命令前；
- 远端烧写中不中断；Boot/Ymodem 不允许强杀；
- 批次结束写 `batch.cancelled` 作为最终终止审计。

### 7.4 配置与安全

- 严格 INI：未知 section/键、重复键、`[DEFAULT]`、类型错误全部在设备 I/O 前失败；
- 密码不在配置中：`ssh/credentials.py` 集中，加载器拒绝 `password` 等键；
- 路径：`pathlib` + `resolve_within` 防穿越；
- 安全例外只能通过配置文件开启（`common.preflight_co0`、`allow_arm_models`），CLI 不提供临时开关；
- 设备锁、包校验、身份/版本门禁不可绕过。

### 7.5 超时与重试

- 所有 SSH 连接、命令、上传、版本读取都有超时参数；
- 破坏性操作默认不自动重试：`flash_retry = 0`；
- 重启每台只下发一次，不重试；
- 重试次数、原因、等待必须可审计（配置 `retry` 用于非破坏性操作）。

## 8. 服务通信模式

| 通道 | 用途 | 实现 |
|---|---|---|
| SSH / SFTP | 命令、脚本上传、文件读写、锁、重启 | `infrastructure/ssh/` |
| xArm SDK | 身份、版本、电机状态、CO0 输出 | `devices/sdk/adapter.py` |
| Studio WebSocket | `get_studio_info` 读取 Studio 版本 | `devices/xarm_controller/studio_ws.py` |
| 网络探测 | 重启后就绪判定：TCP 22 → SSH → 18333 → SDK | `infrastructure/network/reconnect.py` |
| 串口 Boot/Ymodem | 驱动板烧写（控制器端执行） | `ControllerFlashTool` + 控制器端脚本 |
| CRC16 | 串口帧校验，已验证但当前未接线 | `infrastructure/serial/crc16.py` |

通信语义：

- 全部同步、请求-响应；
- 无消息队列、无事件总线；
- 远端命令结果带退出码、stdout/stderr 尾部，用于诊断。

## 9. Python 架构模式

| 模式 | 使用方式 |
|---|---|
| 模块组织 | 按层分目录；每层内部按职责拆文件，不按技术类型堆平 |
| 依赖管理 | `pyproject.toml` extras；基础安装零依赖，设备依赖延迟导入 |
| 面向对象 | 服务类 + 冻结数据类；策略为纯函数/小类 |
| 接口 | `typing.Protocol`（设备端口、进度端口）+ `abc.ABC`（升级器） |
| 上下文管理 | `logging_run()`、`install_sigint_handler()`、传输层 `close()` |
| 异步 | 明确不使用；串行是安全约束，不是实现偷懒 |
| 类型 | 公共 API 全量注解；mypy `disallow_untyped_defs = true` |
| 错误 | 类型化异常 + 稳定错误码，不用字符串分支 |

## 10. 实现模式

### 10.1 窄协议（接口隔离）

```python
# domain/ports.py（节选）
class VersionReadSession(
    DeviceConnection, DeviceVersionReader, VerificationOutputProvider, Protocol
): ...

class PreflightSession(VersionReadSession, DeviceIdentityReader, Protocol): ...

class RebootableSession(DeviceConnection, DeviceRebootControl, Protocol): ...
```

预检、复检、重启分别只依赖自己需要的能力；测试替身不需要实现完整会话。

### 10.2 单一失败出口

```python
# upgrade_orchestrator.py（节选）
def _phase(self, state, stage, phase, work, modules):
    try:
        return work()
    except UpgradeAbort as error:
        self._fail(state, stage, error, phase, modules(error))

def _fail(self, state, stage, error, phase, modules):
    _log_abort(state.log, stage, error)
    self._raise_result(state, error, phase, modules)
```

阶段体不写异常处理，状态映射只在 `failure_policy` 一处。

### 10.3 统一升级器接口

```python
class BaseUpgrader(ABC):
    item: ClassVar[UpgradeItemType]

    @abstractmethod
    def install(self, device, context, package) -> InstallReport: ...

    def cleanup_after_verification(self, device, context) -> tuple[InstallStep, ...]:
        return ()
```

升级器不读版本、不解析包、不重启——这些属于计划与编排。

### 10.4 固定顺序注册表

```python
def create_upgraders(reporter):
    flash_tool = ControllerFlashTool(reporter=reporter)
    by_item = {...}
    return tuple(by_item[item] for item in UPGRADE_ORDER)
```

顺序只有 `domain/policies/ordering.py` 一份定义，配置只能启停模块。

### 10.5 结构化进度

```python
device_log.emit(ProgressEvent(
    name="device.finish",
    level=level,
    index=index,
    total=total,
    state=result.state.value,
    error_code=...,
    fields=(("failed_modules", ", ".join(failed_items)),),
))
```

测试断言事件字段，不绑定英文散文；未来换 JSON renderer 不改调用点。

## 11. 测试架构

| 层级 | 位置 | 内容 |
|---|---|---|
| 单元 | `tests/unit/` | 策略、模型、服务、脚本守卫、旧项目缺陷回归 |
| 集成 | `tests/integration/` | CLI 全流程（无真实设备） |
| 脚本 | `tests/unit/test_hardware_*.py` | 22 个实机诊断脚本的参数/路径/安全门禁 |
| 替身 | `tests/mocks/device_session.py` | 会话协议替身 |
| 夹具 | `tests/support.py`、`tests/conftest.py` | 配置、资源树、替身 |

关键做法：

- 依赖注入替身：`factory`、`reporter`、`clock`、`sleep`；
- 断言结构化结果与 `ProgressEvent` 字段；
- `tests/unit/test_legacy_defect_regressions.py` 用 AST 固化禁止项
  （`GLOBAL`、`gen.coroutine`、无超时远程调用、`json.loads(encoding=)` 等）；
- 硬件脚本测试默认不触网、不写设备；
- 质量门禁 `scripts/check.py`：ruff check → ruff format --check → mypy src → pytest。

## 12. 部署架构

```mermaid
flowchart LR
    PC["操作员 PC<br/>Python 3.10+"] -->|pip install -e . / [device]| PKG["xarm_upgrader 包"]
    PKG --> CFG["upgrade_config.ini<br/>+ ips.txt"]
    PKG --> RES["packages/ + tools/<br/>厂商制品，不入库"]
    PKG --> LOG["log/upgrade.log<br/>10MB × 5 轮转"]
    PKG -->|SSH 22 / SFTP| CTRL["控制器"]
    PKG -->|SDK| CTRL
    PKG -->|WebSocket| STUDIO["Studio 服务"]
```

- 部署目标是 PC 侧工具，不部署到控制器；
- 无容器、无编排、无数据库；
- 配置随现场；包与工具由厂商离线分发；
- Windows/Linux 均可，实际 SDK 兼容性需目标环境验证。

## 13. 扩展与演进

| 扩展点 | 方式 | 注意 |
|---|---|---|
| 新机型 | `policies/identity.py` 支持矩阵 + 真机验收 | 不得把未验证机型标为支持 |
| 新升级模块 | 实现 `BaseUpgrader` + 加入 registry + 更新 `UPGRADE_ORDER` | 顺序属于安全契约，不能由配置改变 |
| 新设备类型 | 实现 `DeviceSession` + `DeviceFactory` | 每台新会话；不得复用连接 |
| JSON 审计日志 | 实现新的 `ProgressRenderer` | 不改调用点 |
| x86 控制器 | 预留接口，当前未实现 | 需要新的烧写与启动路径 |
| 串口直连 | `infrastructure/serial/crc16.py` 已就绪 | 协议细节必须来自正式资料 |
| 新诊断脚本 | 复用 `probes/runner.py` 与 `probes/report.py` | 不复制报告投影 |

不建议的扩展：

- 引入线程/asyncio 并发（违反串行安全约束）；
- 在 CLI 增加绕过门禁的临时开关；
- 让升级器自行读版本/选包（会产生第二个计划来源）；
- 自动清理残留设备锁（需要人工确认设备状态）。

## 14. 架构决策记录（ADR）

### ADR-01 分层 + 端口/适配器，而不是微服务

- **背景**：单机工业升级工具，无服务端、无多租户。
- **决策**：进程内分层，设备能力用 Protocol 隔离。
- **后果**：部署简单、测试可替换；跨进程扩展需要重新设计。

### ADR-02 先计划、后写入

- **背景**：错误包/错误设备会造成不可逆损坏。
- **决策**：预检生成冻结 `UpgradePlan`，全部校验通过后才取锁写设备。
- **后果**：多一次读取开销；换来可审计与可阻断。

### ADR-03 取消与失败是兄弟异常

- **背景**：`except UpgradeError` 的捕获顺序曾可能把 Ctrl+C 记为失败。
- **决策**：`UpgradeCancelled` 不继承 `UpgradeError`；状态映射集中到 `failure_policy`。
- **后果**：所有处理路径必须显式考虑取消；换来稳定语义。

### ADR-04 严格串行

- **背景**：控制器、串口和烧写窗口不能并发访问。
- **决策**：批次、模块、关节轴全部同步串行。
- **后果**：吞吐受限；故障隔离和审计简单。

### ADR-05 显式组合根，禁止全局单例

- **背景**：旧项目 `GLOBAL` 单例导致状态不可控。
- **决策**：`api.build_batch_manager()` 统一装配，构造器注入。
- **后果**：测试与诊断脚本可替换协作者；调用方需要显式传参。

### ADR-06 进度端口放在包根

- **背景**：Application/Device/Upgrade 都需要日志，但不能互相依赖。
- **决策**：`progress.py` 作为跨层模块，定义 `ProgressReporter` / `ProgressEvent`。
- **后果**：新增一层共享词汇；避免反向依赖。

### ADR-07 日志句柄代替全局配置

- **背景**：旧的全局 `configure_logging` 会覆盖宿主 handler。
- **决策**：`logging_run()` 返回 `LoggingRun`，只管理自己附加的 handler。
- **后果**：可安全嵌入宿主进程；CLI/API 需显式管理生命周期。

### ADR-08 协作式设备锁

- **背景**：两个操作员可能同时升级同一控制器。
- **决策**：设备端锁文件记录 PID/时间/客户端/任务；残留与跨客户端一律拒绝，不自动删除。
- **后果**：需要人工处理残留锁；不能阻止第三方工具。

### ADR-09 破坏性操作零自动重试

- **背景**：烧写失败后的设备状态不可盲猜。
- **决策**：`flash_retry = 0`；重启只下发一次。
- **后果**：失败需要人工恢复；避免重复烧写扩大故障。

### ADR-10 安全例外只能由配置文件开启

- **背景**：现场需要 CO0 预检辅助，但 CLI 临时开关容易被误用。
- **决策**：只允许 `common.preflight_co0` 与 `allow_arm_models`，默认关闭。
- **后果**：变更需要改配置并留痕；CLI 契约更窄。

## 15. 架构治理

| 机制 | 内容 |
|---|---|
| 规则文件 | `AGENTS.md` 第 1–20 条为硬约束（协议、写门禁、顺序、重试、日志） |
| 单一实现 | 顺序、板号表、锁、版本读取、架构门禁、包校验各只有一份 |
| 文档同步 | `ARCHITECTURE.md`、`PROJECT_MAP.md`、`ARCHITECTURE_DIAGRAMS.md`、`UPGRADE_FLOW.md` |
| 自动化门禁 | `python scripts/check.py`：ruff + format + mypy + pytest |
| 回归守卫 | `test_legacy_defect_regressions.py` 用 AST 扫描禁止项 |
| 硬件证据 | 新机型/新协议必须有 `docs/HARDWARE_TESTS.md` 记录，否则不得宣称支持 |
| 契约保护 | CLI 参数、退出码、API 签名变更需显式说明，不得静默修改 |

## 16. 新开发蓝图

### 16.1 新增一个升级模块

1. 在 `domain/enums/modules.py` 增加 `UpgradeItemType`；
2. 在 `domain/policies/ordering.py` 的 `UPGRADE_ORDER` 中加入位置（安全评审）；
3. 在 `upgrades/` 下实现 `BaseUpgrader` 子类与 installer；
4. 在 `upgrades/registry.py` 注册；
5. 在 `config/loader.py` 增加目标版本键与本地资源校验；
6. 扩展 `VerificationService` 的版本判定；
7. 增加单元测试、集成测试和硬件测试记录。

### 16.2 新增一个设备类型

1. 实现 `domain/ports.py` 的 `DeviceSession`；
2. 实现 `application/ports.py` 的 `DeviceFactory`；
3. 在组合根选择工厂；
4. 确保 `open()` 不连接、`close()` 释放锁、`reboot()` 使会话失效；
5. 用只读诊断脚本先验证 SDK 返回结构。

### 16.3 新增日志字段

1. 优先扩展 `ProgressEvent` 的结构化字段；
2. 在 `ProgressRenderer` 决定展示方式；
3. 测试断言字段，不断言整句文本；
4. 不新增第二套 logger 或全局 handler。

### 16.4 常见陷阱

- 在升级器里读版本或选包 → 产生第二份计划来源；
- 在阶段里自己 `except` 并构造结果 → 破坏单一失败出口；
- 在 CLI 增加绕过门禁的开关；
- 在模块失败后自动重启/恢复驱动；
- 在串口烧写中响应取消并强杀远端进程；
- 复制升级顺序、板号映射或版本规则；
- 用异常文本做分支；
- 在日志里输出密码、Token 或完整认证配置。

---

## 附：与现有文档的关系

| 文档 | 内容 |
|---|---|
| `docs/ARCHITECTURE.md` | 设计规则与边界（规范性） |
| `docs/PROJECT_MAP.md` | 分层、流程、状态机、时序图 |
| `docs/ARCHITECTURE_DIAGRAMS.md` | C4、依赖规则、组合根、窄会话静态视图 |
| `docs/UPGRADE_FLOW.md` | 流程、退出码、复检与 CO0 规则 |
| `docs/MODULES.md` | 六类模块的包规则与接口 |
| `docs/CONFIGURATION.md` | INI 全部字段与安全例外 |
| `docs/TESTING.md` | 测试层级、故障注入、硬件验收 |
| `docs/HARDWARE_TESTS.md` | 真机验证记录与已知边界 |
| **本文** | 面向“看懂全项目”的架构蓝图与开发指南 |

> 维护建议：任何新增层、端口、组合根装配、固定顺序或安全门禁的变化，
> 都应同时更新本文与 `PROJECT_MAP.md` 的对应图。
