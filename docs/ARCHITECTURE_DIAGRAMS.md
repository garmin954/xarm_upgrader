# ARCHITECTURE_DIAGRAMS.md — 静态架构视图

本文补充 [`PROJECT_MAP.md`](PROJECT_MAP.md) 未覆盖的静态视图：C4 上下文与
容器、依赖规则、组合根装配、驱动烧写数据流、窄会话协议和最终目录结构。

分工：

- **本文**：系统边界、组件静态关系、允许/禁止的依赖、装配与数据流；
- **`PROJECT_MAP.md`**：批次流程、单设备状态机、执行时序、计划生成、CO0
  预检与复检流程；
- **`ARCHITECTURE.md`**：分层职责、设计约束与边界规则。

图中的组件名、端口和调用方向与当前代码保持一致；流程变化时三份文档
要一起更新。

## 1. C4 Level 1：系统上下文

```mermaid
flowchart TB
    OP["操作员 / 产线工程师"]

    subgraph SYS["xarm-upgrader"]
        ENTRY["CLI / Python API"]
        CORE["批次编排<br/>设备适配<br/>六类升级模块"]
    end

    CFG["upgrade_config.ini<br/>ips.txt"]
    PKG["packages/<br/>固件 / Studio / 驱动 BIN"]
    TOOLS["tools/arm_tool.tar.gz<br/>tools/x86_tool.tar.gz"]
    CTRL["DG1000 控制器<br/>aarch64 / x86_64 Linux"]
    STUDIO["控制器上的 Studio<br/>WebSocket 18333"]
    FLASH["控制器上的 flash.py<br/>YMODEM 烧写"]
    ARM["xArm 机械臂<br/>XF / XI / XS"]

    OP -->|命令行或 Python 调用| ENTRY
    ENTRY --> CORE
    CFG --> CORE
    PKG --> CORE
    TOOLS --> CORE
    CORE -->|SSH 22 / SFTP| CTRL
    CORE -->|xArm SDK 连接| CTRL
    CORE -->|get_studio_info| STUDIO
    CTRL --- STUDIO
    CORE -.->|上传并执行| FLASH
    CTRL -->|CAN / 串口| ARM
    FLASH -->|烧写驱动板| ARM
```

边界说明：

- 本工具不直接接触关节驱动器；驱动烧写由控制器上的 `flash.py` 完成。
- Studio 版本不是从配置文件读，而是通过 18333 WebSocket 的
  `get_studio_info` 读取（见 `docs/MODULES.md`）。
- SDK 连接由第三方 xArm SDK 建立，本项目不硬编码其内部端口。

## 2. C4 Level 2：容器与组件

```mermaid
flowchart TB
    subgraph ENTRY["入口层"]
        CLI["cli.py<br/>参数 / 打印 / 退出码"]
        CR["cli_runtime.py<br/>入口策略 / 目标 / 日志 / 取消"]
        UP["upgrader.py<br/>XarmUpgrader 唯一公开操作入口"]
        RESULT["results.py<br/>公开 SDK 结果契约"]
        OPS["operations.py<br/>build_batch_manager / build_xarm_upgrader 组合点"]
        CLI --> CR
        CR --> UP
        UP --> OPS
    end

    subgraph APP["Application 编排层"]
        BM["BatchManager<br/>逐台串行 / 会话生命周期"]
        OR["UpgradeOrchestrator<br/>单设备阶段中止"]
        PF["PreflightService<br/>本地校验 + 快照 + 计划"]
        DSR["DeviceSnapshotReader<br/>身份 / 版本 / CO0 窗口"]
        PA["PlanAssembler<br/>固定顺序 + 唯一包"]
        RUN["DeviceUpgradeRunner<br/>逐模块执行"]
        RB["RebootService<br/>唯一一次重启"]
        VER["VerificationService<br/>重启后复检"]
        RES["ResultService<br/>结果与状态映射"]
    end

    subgraph DOMAIN["Domain 领域层"]
        MODELS["models/<br/>DeviceInfo / Version / UpgradePlan"]
        POLICIES["policies/<br/>identity / architecture / boot<br/>ordering / version_policy"]
        PORTS["ports.py<br/>窄会话协议"]
    end

    subgraph ADAPTER["设备适配层"]
        FAC["XArmControllerFactory"]
        SESSION["XArmControllerSession<br/>SSH / SDK / 锁 / 重启"]
        WS["studio_ws.py<br/>Studio WebSocket"]
        SDK["sdk/adapter.py<br/>xArm SDK"]
    end

    subgraph UPG["升级模块层"]
        REG["registry.create_upgraders()"]
        FW["Firmware / Studio"]
        DRV["Servo / EndIO / Safe / PWR"]
        FT["ControllerFlashTool<br/>（四个驱动升级器共享）"]
    end

    subgraph INFRA["Infrastructure"]
        SSH["ssh/<br/>命令 / 上传 / 超时"]
        NET["network/reconnect.py"]
        LOG["logging/<br/>上下文 / 脱敏 / run_output"]
    end

    PROG["progress.py<br/>跨层进度端口"]

    OPS --> BM
    OPS --> REG
    OPS --> FAC
    CR --> PF
    CR --> LOG
    UP --> LOG
    BM --> OR
    BM --> RES
    OR --> PF
    OR --> RUN
    OR --> RB
    OR --> VER
    PF --> DSR
    PF --> PA
    RUN --> REG
    REG --> FW
    REG --> DRV
    DRV --> FT
    FAC --> SESSION
    SESSION --> SDK
    SESSION --> SSH
    SESSION --> NET
    SESSION --> WS
    FW --> SESSION
    DRV --> SESSION
    APP -.->|依赖协议| PORTS
    DOMAIN --> PROG
    ADAPTER --> PROG
    UPG --> PROG
    INFRA --> PROG
```

读图要点：

- `BatchManager` 只做批次循环和会话生命周期；单设备流程全部在
  `UpgradeOrchestrator`，不存在多层 Manager 互相转发。
- `PreflightService` 是稳定 facade，内部固定为“本地校验 → 设备快照 →
  计划装配”三段；CLI/API/诊断脚本只依赖这两个方法。
- 四个驱动升级器共享一个 `ControllerFlashTool` 实例；板号与 BIN 名称只在
  `BOARD_SPECS` 维护。
- Application / Device / Upgrade 层只通过 `progress.py` 的端口输出进度；
  入口层通过 `RunOutput` 统一适配日志目录、`Logger`、`ProgressReporter` 与默认输出。
- `cli.py` 只做参数解析、结果渲染和退出码映射；目标策略、日志生命周期、
  SIGINT 取消与操作调用集中在 `cli_runtime.py`。

## 3. 依赖规则

### 3.1 允许的依赖方向

```mermaid
flowchart LR
    ENTRY["cli.py / cli_runtime.py / upgrader.py / results.py"] --> OPS["operations.py"]
    OPS --> APP["application/"]
    OPS --> CFG["config/"]
    OPS --> DEV["devices/"]
    OPS --> REG["upgrades/registry"]
    OPS --> LOG["infrastructure/logging"]
    ENTRY --> CFG
    ENTRY --> APP
    ENTRY --> LOG
    APP --> DOM["domain/"]
    APP --> SHARED["progress.py"]
    APP --> VAL["upgrades/package_validation<br/>upgrades/base"]
    CFG --> DOM
    DEV --> DOM
    DEV --> INF["infrastructure/"]
    DEV --> SHARED
    UPG["upgrades/"] --> DOM
    UPG --> INF
    UPG --> SHARED
    INF --> DOM
    PROBES["probes/"] --> DOM
```

说明：

- `application/` 只依赖 `upgrades/package_validation.py` 与
  `upgrades/base.py` 两个契约，不依赖具体升级器。
- `upgrades/` 使用 `infrastructure/ssh/output.py`、`logging/redaction.py`
  这类纯函数；不直接执行 SSH 命令。
- `infrastructure/` 使用 `domain/` 的异常与结果模型，便于把底层失败翻译
  成稳定错误码；不反向依赖上层。

### 3.2 依赖矩阵

| 导入方 \ 被导入 | domain | config | application | devices | upgrades | infrastructure | progress |
|---|---|---|---|---|---|---|---|
| `cli.py` / `cli_runtime.py` / `upgrader.py` / `results.py` | ✅ | ✅ | ✅ | ❌ | ❌ | ✅（logging / run_output） | ✅ |
| `operations.py` | ✅ | ✅ | ✅ | ✅（组合根） | ✅（registry） | ✅（logging） | ✅ |
| `application/` | ✅ | ✅ | — | ❌ | ✅（validation / base） | ❌ | ✅ |
| `devices/` | ✅ | ❌ | ❌ | — | ❌ | ✅ | ✅ |
| `upgrades/` | ✅ | ❌ | ❌ | ❌ | — | ✅（纯函数） | ✅ |
| `domain/` | — | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| `infrastructure/` | ✅ | ❌ | ❌ | ❌ | ❌ | — | ✅ |
| `config/` | ✅ | — | ❌ | ❌ | ❌ | ❌ | ❌ |
| `probes/` | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |

“❌”是实际核对过的禁止方向，不是建议。新增代码若需要打破其中
一条，应先改分层文档并说明理由，而不是直接加 import。

### 3.3 唯一可信实现

| 业务规则 | 唯一实现位置 |
|---|---|
| 架构门禁（`uname -m` + 18330 交叉校验） | `devices/xarm_controller/architecture.py` |
| Studio WebSocket 协议与版本解析 | `devices/xarm_controller/studio_ws.py` |
| 版本读取范围与严格策略 | `devices/xarm_controller/version_reader.py` |
| 包校验与唯一包解析 | `upgrades/package_validation.py` |
| 板号 → 模块 → 远端 BIN | `upgrades/drivers/board.py::BOARD_SPECS` |
| 驱动烧写成功判据 | `upgrades/drivers/flash_tool.py::evaluate_flash_output` |
| 固定升级顺序 | `domain/policies/ordering.py::UPGRADE_ORDER` |
| 失败 → 设备状态映射 | `application/failure_policy.py` |
| 进度事件与文本渲染 | `progress.py` |
| 诊断脚本 JSON 投影 | `probes/report.py` |

## 4. 组合根装配

批次装配共享同一个生产入口：`operations.build_batch_manager()`；主动重启、解锁与
版本读取由 `XarmUpgrader` 直接组合对应命令；需要注入替代设备适配器时统一通过
`operations.build_xarm_upgrader()`。所有协作者显式传参，
没有全局单例，也没有隐藏的模块级状态。

```mermaid
flowchart TD
    OPS["operations.build_batch_manager(factory, reporter)"]

    REP["LoggingProgressReporter<br/>（或调用方注入的 reporter）"]
    RES["ResultService"]

    subgraph PRE["PreflightService"]
        PV["PackageValidator"]
        DSR["DeviceSnapshotReader"]
        PA["PlanAssembler"]
    end

    RUN["DeviceUpgradeRunner"]
    REG["create_upgraders(reporter)"]
    UPG["Firmware / Studio<br/>Servo / EndIO / Safe / PWR"]
    FT["ControllerFlashTool<br/>共享实例"]

    RB["RebootService"]
    VER["VerificationService"]
    OR["UpgradeOrchestrator"]
    BM["BatchManager"]
    FAC["XArmControllerFactory<br/>（或测试注入的 factory）"]

    OPS --> REP
    OPS --> RES
    OPS --> PRE
    OPS --> RUN
    OPS --> RB
    OPS --> VER
    OPS --> OR
    OPS --> BM
    OPS --> FAC

    PRE --> PV
    PRE --> DSR
    PRE --> PA

    RUN --> REG
    REG --> UPG
    UPG --> FT

    OR --> PRE
    OR --> RUN
    OR --> RB
    OR --> VER
    OR --> RES

    BM --> FAC
    BM --> OR
    BM --> RES
```

约束：

- 主动重启、解锁与版本读取分别由 `XarmUpgrader.reboot()`、
  `unlock()`、`get_current_versions()` 组合对应命令：
  `RebootCommand` / `UnlockCommand` / `CurrentVersionsCommand` +
  `DeviceSnapshotReader` + `RebootService` / `XArmControllerFactory`；
  不与升级批次共用 `BatchManager`。
- 诊断脚本复用同一份装配，只替换 `factory`（例如包一层只读代理），
  不复制 `PreflightService` / `DeviceUpgradeRunner` 的组合。
- `reporter` 由组合根选择一个落点后贯穿全部协作者；测试注入收集器或
  `NULL_PROGRESS_REPORTER`。
- `XarmUpgrader` 与 `cli_runtime.py` 通过 `RunOutput` 共用同一套输出适配与
  handler 生命周期；`ConfigState` 管理配置快照与持久化，`TargetPolicy` /
  `TargetSet` 管理目标优先级与 held targets。
- 设备工厂 seam 只在 `operations.py` 组合点注入：`operations.build_xarm_upgrader()`
  供诊断脚本与测试替换适配器，公开 `XarmUpgrader` 构造器不暴露 `factory`。
- `RebootService` / `VerificationService` 不知道彼此存在，重启与复检的
  先后顺序只由 `UpgradeOrchestrator` 决定。

## 5. 驱动烧写数据流

驱动模块是“计划 → 包 → 板号 → 烧写 → 复检”最长的一条链路。下图只画数据
与判定，不画日志和异常类型。

```mermaid
flowchart TD
    CFG["配置目标版本"] --> PLAN["PlanAssembler"]
    VERS["DeviceVersions<br/>servo 逐轴 / end_io"] --> PLAN
    PLAN --> PV["PackageValidator.resolve"]
    PV --> RULES["drivers/package_rules<br/>唯一匹配 + 同 major + 固定前缀"]
    RULES --> PKG["Package<br/>path / sha256 / size"]
    PKG --> ITEM["UpgradeItem = READY"]

    ITEM --> RUN["DeviceUpgradeRunner"]
    RUN --> UPG["Servo / EndIO / Safe / PWR Upgrader"]
    UPG -->|board_ids| IDS["BOARD_SPECS<br/>servo_board_ids(axis_count)"]
    IDS --> REQ["BoardRequest<br/>board_id + package"]
    UPG --> TOOL["ControllerFlashTool.flash"]

    TOOL --> GATE{"包含 Servo?<br/>全部关节断使能?"}
    GATE -->|否 / 读不到| FAIL1["FAILED<br/>上传前阻断"]
    GATE -->|是| PREP["按架构上传 arm_tool/x86_tool.tar.gz<br/>解压 flash.py<br/>按远端名上传 BIN（同名只传一次）"]

    PREP --> LOOP["逐板执行 flash.py<br/>axis board_id {0|1} 600 [io_version]<br/>失败按 common.retry 重执行"]
    LOOP --> VERDICT{"退出码 0<br/>ALL_SUCCEED_FLAG:T<br/>无 SINGLE_SUCCEED_FLAG:F?"}
    VERDICT -->|否，重试耗尽| FAIL2["该板 FAILED<br/>attempts=N，立即停止"]
    VERDICT -->|是| MORE{"还有板?"}
    MORE -->|是| LOOP
    MORE -->|否| OK["FlashSession.succeeded"]
    OK --> REPORT["InstallReport"]
    REPORT --> REBOOT["全部模块成功后唯一一次重启"]
    REBOOT --> VERIFY["重启后复检真实版本"]
```

关键事实：

- `flash.py` 失败时进程退出码仍是 0，所以**不能**用退出码判断烧写成功；
  必须同时满足 `ALL_SUCCEED_FLAG:T` 且没有 `SINGLE_SUCCEED_FLAG:F`。
- 单板失败后按 `common.retry` 重新执行 `flash.py`（前 3 次软重启参数、第 4 次起
  硬重启参数）；重试耗尽仍失败则立即停止后续板卡，不恢复 `amba-pl011`、不重启服务。
- 真正是否生效只由重启后的版本复检确认。
- 9 号末端板需要当前 End IO 版本选择 Boot ID；版本不可解析时拒绝烧写，
  不填默认值。

## 6. 窄会话协议

`DeviceSession` 是完整能力；需要更少能力的服务依赖更窄的组合协议，测试可
只实现自己用到的方法。

```mermaid
flowchart LR
    subgraph NARROW["组合协议"]
        PRE["PreflightSession"]
        VRS["VersionReadSession"]
        RBS["RebootableSession"]
        FULL["DeviceSession"]
    end

    subgraph CAP["能力协议"]
        CON["DeviceConnection<br/>ip / connect / close"]
        IDR["DeviceIdentityReader<br/>identity / architecture"]
        VER["DeviceVersionReader<br/>versions / strict"]
        MOT["MotorStateReader<br/>motor enable states"]
        REM["DeviceRemoteOperations<br/>upload / execute"]
        REB["DeviceRebootControl<br/>reboot / wait ready"]
        LOCK["UpgradeLockOwner<br/>acquire / release"]
        OUT["VerificationOutputProvider<br/>verification_output"]
    end

    PRE --> CON
    PRE --> IDR
    PRE --> VER
    PRE --> OUT

    VRS --> CON
    VRS --> VER
    VRS --> OUT

    RBS --> CON
    RBS --> REB

    FULL --> CON
    FULL --> IDR
    FULL --> VER
    FULL --> MOT
    FULL --> REM
    FULL --> REB
    FULL --> LOCK
    FULL --> OUT
```

| 调用方 | 依赖的协议 |
|---|---|
| `DeviceSnapshotReader` / `PreflightService` | `PreflightSession` |
| `VerificationService` | `VersionReadSession` |
| `RebootService` | `RebootableSession` |
| `DeviceUpgradeRunner` / 升级器 / `ControllerFlashTool` | `DeviceSession` |
| `BatchManager` | `DeviceSession`（只用于 `close()`） |

## 7. 最终目录结构

```text
src/xarm_upgrader/
├── upgrader.py             # XarmUpgrader 唯一公开操作入口
├── results.py              # 公开 SDK 结果契约（结果模型/状态/错误码）
├── operations.py           # build_batch_manager / build_xarm_upgrader 组合点
├── cli.py                  # 参数、打印、退出码
├── cli_runtime.py          # CLI 入口策略：目标 / 输出生命周期 / 取消 / 调用
├── progress.py             # 跨层进度端口（不属于任何一层）
├── exit_codes.py
├── application/            # 编排：批次、单设备、预检、执行、重启、复检、结果
│   ├── batch_manager.py
│   ├── upgrade_orchestrator.py
│   ├── preflight_service.py
│   ├── device_snapshot_reader.py
│   ├── plan_assembler.py
│   ├── co0_version_window.py
│   ├── device_upgrade_runner.py
│   ├── reboot_command.py
│   ├── reboot_service.py
│   ├── unlock_command.py
│   ├── current_versions_command.py
│   ├── verification_service.py
│   ├── result_service.py
│   ├── failure_policy.py
│   ├── report_projection.py
│   ├── cancellation_service.py
│   ├── lock_release.py
│   ├── models.py
│   └── ports.py            # 仅 DeviceFactory（依赖 AppConfig）
├── domain/                 # 模型、枚举、策略、异常、端口；不依赖第三方 I/O
│   ├── models/
│   ├── enums/
│   ├── policies/           # identity / architecture / boot / ordering / version
│   ├── ports.py
│   ├── cancellation.py
│   └── exceptions.py
├── devices/
│   ├── device_factory.py
│   ├── lock.py
│   ├── sdk/adapter.py
│   └── xarm_controller/    # session / identity / architecture
│                           # version_reader / studio_ws / verification_output
├── upgrades/
│   ├── base.py
│   ├── registry.py
│   ├── package_rules.py
│   ├── package_validation.py
│   ├── firmware/           # installer / package
│   ├── studio/             # installer / service / package / layout / script
│   └── drivers/            # board.py / upgraders.py / flash_tool.py
│                           # upgrader_base.py / package_rules.py
├── infrastructure/
│   ├── ssh/                # transport / command / credentials / output
│   ├── network/reconnect.py
│   ├── logging/            # context / redaction / run_output
│   └── serial/crc16.py     # 当前未接线的扩展点
├── config/                 # loader / models / ips / store / state / targets
├── probes/                 # runner.py / report.py（诊断脚本共用）
└── utils/paths.py
```

## 8. 新增或修改时改哪里

| 需求 | 只改这里 |
|---|---|
| 新增一类驱动板（例如基板） | `drivers/board.py::BOARD_SPECS`；若流程不同再加一个 Upgrader |
| 调整板卡 BIN 文件名 | `drivers/board.py::BOARD_SPECS` |
| 调整包命名/唯一匹配规则 | `upgrades/package_rules.py` 或 `drivers/package_rules.py` |
| 调整模块顺序 | `domain/policies/ordering.py::UPGRADE_ORDER` |
| 调整失败 → 设备状态 | `application/failure_policy.py` |
| 调整进度日志文本 | `progress.py::TextProgressRenderer` |
| 新增诊断脚本 | 复用 `probes/runner.py`、`probes/report.py`、`operations.build_batch_manager()`；需要替换设备适配器时用 `operations.build_xarm_upgrader(..., factory=...)` |
| 新增 CLI 参数 | `cli.py`；业务参数进入 `BatchRequest` / `AppConfig` |
| 调整目标优先级或默认 IP 文件策略 | `config/targets.py::TargetPolicy` / `TargetSet` |
| 调整日志输出适配或 handler 生命周期 | `infrastructure/logging/run_output.py::RunOutput` |
| 调整配置读写/快照刷新 | `config/state.py::ConfigState` + `config/store.py` |
| 新增 CLI 模式或入口策略 | `cli_runtime.py`；`cli.py` 只加参数解析与渲染 |
| 新增设备型号 | `devices/xarm_controller/` + `domain/policies/identity.py`；未经硬件验证不得标记为正式支持 |

判断标准：如果一个需求需要同时修改五个以上互不相关的文件，先检查是不是
规则又被复制了一份；如果是新业务，再评估应放在哪个现有模块内，而不是新建
一层 Service。
