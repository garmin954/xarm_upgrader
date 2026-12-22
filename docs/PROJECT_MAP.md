# PROJECT_MAP.md — 项目结构与流程总图

本文用 Mermaid 图描述项目的分层、代码组织、批次流程、单设备状态机、
模块计划和重启后复检。图与 `docs/ARCHITECTURE.md`、`docs/UPGRADE_FLOW.md`
配合阅读；静态视图（C4、依赖规则、组合根装配、驱动烧写数据流、窄会话
协议）见 [`ARCHITECTURE_DIAGRAMS.md`](ARCHITECTURE_DIAGRAMS.md)。
流程变化时同步更新本文与静态视图。

## 1. 一句话理解项目

```text
读取配置和 IP → 本地资源预检 → 逐台连接设备 → 读身份/版本并生成完整计划
→ 获取设备锁 → 按固定顺序安装模块 → 全部成功后只重启一次
→ 重启后复检六类版本 → 清理并汇总结果
```

三条贯穿全局的约束：

1. **先计划、后写入**：`UpgradePlan` 构建完成并通过身份、版本、包校验后，
   才允许获取设备锁和写设备。
2. **严格串行**：批次内逐台、设备内逐模块、关节逐轴；不引入线程或并发。
3. **失败即停当前设备**：任一模块失败不重启控制器；批次继续下一台，
   仅操作员取消会阻止后续 IP。

## 2. 分层架构与依赖方向

```mermaid
flowchart TB
    subgraph ENTRY["入口层"]
        CLI["CLI<br/>upgrade.py / cli.py"]
        API["Public API<br/>upgrader.py::XarmUpgrader<br/>results.py::结果契约"]
        CFG["配置与 IP 解析<br/>config/loader.py / config/ips.py"]
    end

    subgraph APP["应用编排层 Application"]
        BM["BatchManager<br/>逐台串行 / 失败隔离"]
        OR["UpgradeOrchestrator<br/>单设备流程与状态转换"]
        PS["PreflightService<br/>身份 / 版本 / 包校验"]
        DSR["DeviceSnapshotReader<br/>连接 / 身份 / 版本快照"]
        RUN["DeviceUpgradeRunner<br/>固定顺序执行模块"]
        REB["RebootService<br/>唯一一次整机重启"]
        VER["VerificationService<br/>重启后六类复检"]
        RES["ResultService<br/>设备/批次结果"]
        CAN["CancellationService<br/>Ctrl+C 安全边界"]
        RC["RebootCommand<br/>用户主动重启"]
    end

    subgraph DOMAIN["领域层 Domain（不依赖第三方 I/O）"]
        MODELS["模型<br/>DeviceInfo / Version / UpgradePlan<br/>UpgradeItem / UpgradeResult"]
        POLICY["策略<br/>identity / architecture / boot<br/>version_policy / ordering"]
        ENUMS["枚举与异常<br/>DeviceState / ModuleState<br/>UpgradeAbort（错误 / 取消）"]
    end

    subgraph SHARED["跨层共享模块"]
        PROG["progress.py<br/>进度端口（不属于任何一层）"]
    end

    subgraph DEVICE["设备与升级模块层"]
        FACTORY["XArmControllerFactory<br/>每台设备独立会话"]
        SESSION["XArmControllerSession<br/>身份 / 版本 / 锁 / 重启"]
        SDK["XArmSdkAdapter<br/>SDK 只读/控制调用"]
        UPG["六类 Upgrader<br/>Firmware → Studio → Servo<br/>→ End IO → Safe → PWR"]
        LOCK["设备端升级锁"]
    end

    subgraph INFRA["基础设施层 Infrastructure"]
        SSH["SSH / SFTP<br/>命令、上传、超时"]
        SERIAL["serial/crc16.py<br/>CRC16 工具，当前未接线"]
        LOG["日志 / 上下文 / 脱敏"]
    end

    APP -.-> PROG
    DEVICE -.-> PROG
    UPG -.-> PROG
    INFRA -.-> PROG

    CLI --> API
    CLI --> CFG
    API --> CFG
    API --> BM
    API --> RC
    RC --> DSR
    RC --> REB
    BM --> OR
    BM --> RES
    BM --> FACTORY
    OR --> PS
    OR --> RUN
    OR --> REB
    OR --> VER
    OR --> RES
    OR --> CAN
    PS --> DSR
    PS --> SESSION
    DSR --> SESSION
    RUN --> UPG
    UPG --> SESSION
    UPG --> SDK
    UPG --> SSH
    UPG --> SERIAL
    FACTORY --> SESSION
    SESSION --> SDK
    SESSION --> SSH
    SESSION --> LOCK
    PS -.使用模型/策略.-> MODELS
    PS -.架构解析/支持范围.-> POLICY
    RUN -.使用模型/策略.-> MODELS
    VER -.使用模型/策略.-> MODELS
    MODELS --> POLICY
    MODELS --> ENUMS

    classDef domain fill:#eef7ff,stroke:#3b82f6,color:#1e3a5f
    class MODELS,POLICY,ENUMS domain
```

读图要点：

- CLI/API 只负责参数、调用和退出码，不直接调用某个升级器；
- Application 负责流程，不实现 SSH/串口协议细节；
- Domain 只放模型、策略、状态和异常，不导入 Paramiko、pyserial 等；
- Device/Upgrade 层把设备能力封装成接口，Infrastructure 提供具体实现。

## 3. 代码组织地图

```mermaid
flowchart LR
    ROOT["src/xarm_upgrader"]

    ROOT --> ENTRY["入口"]
    ENTRY --> E1["cli.py<br/>参数 / 打印 / 退出码"]
    ENTRY --> E6["cli_runtime.py<br/>目标 / 日志生命周期 / 取消 / 调度"]
    ENTRY --> E4["upgrader.py<br/>XarmUpgrader 唯一公开操作入口"]
    ENTRY --> E7["results.py<br/>公开 SDK 结果契约"]
    ENTRY --> E5["operations.py<br/>build_batch_manager / build_xarm_upgrader 组合点"]
    ENTRY --> E3["exit_codes.py"]

    ROOT --> PROG["progress.py<br/>跨层进度端口"]

    ROOT --> APP["application/"]
    APP --> A1["batch_manager.py<br/>批次循环"]
    APP --> A2["upgrade_orchestrator.py<br/>单设备编排"]
    APP --> A3["preflight_service.py<br/>计划构建"]
    APP --> A4["device_upgrade_runner.py<br/>模块执行"]
    APP --> A5["reboot_service.py<br/>重启等待"]
    APP --> A6["verification_service.py<br/>复检"]
    APP --> A7["result_service.py<br/>结果汇总"]
    APP --> A8["cancellation_service.py<br/>取消令牌"]

    ROOT --> DOM["domain/"]
    DOM --> D1["models/<br/>device / version / upgrade / results"]
    DOM --> D2["policies/<br/>identity / architecture / boot<br/>version / ordering"]
    DOM --> D3["enums/<br/>states / modules / errors / device"]
    DOM --> D4["ports.py<br/>设备/输出控制接口"]
    DOM --> D5["exceptions.py"]

    ROOT --> DEV["devices/"]
    DEV --> V1["device_factory.py"]
    DEV --> V2["xarm_controller/<br/>session / identity / architecture<br/>version_reader / studio_ws<br/>verification_output"]
    DEV --> V3["sdk/adapter.py"]
    DEV --> V4["lock.py"]

    ROOT --> UPG["upgrades/"]
    UPG --> U1["base.py / registry.py /<br/>package_rules.py / package_validation.py"]
    UPG --> U2["firmware/"]
    UPG --> U3["studio/"]
    UPG --> U4["drivers/<br/>board.py / upgraders.py<br/>flash_tool.py / package_rules.py"]

    ROOT --> INF["infrastructure/"]
    INF --> I1["ssh/"]
    INF --> I2["serial/<br/>crc16.py（未接线）"]
    INF --> I4["network/"]
    INF --> I5["logging/<br/>上下文 / 脱敏 / run_output"]

    ROOT --> PROBES["probes/"]
    PROBES --> P1["runner.py<br/>Step / run_step / boot_id"]
    PROBES --> P2["report.py<br/>plan / batch / versions 投影"]

    ROOT --> CFG["config/<br/>loader / models / ips / store<br/>state / targets"]
    ROOT --> UTIL["utils/<br/>paths"]
```

## 4. 批次串行流程

```mermaid
flowchart TD
    START["CLI/API 调用 XarmUpgrader.run()"] --> LOAD["加载配置、IP 列表"]
    LOAD --> LOCAL{"本地资源预检<br/>包/工具/目录是否完整?"}
    LOCAL -->|失败| EXIT2["ConfigurationError<br/>退出码 2"]
    LOCAL -->|通过| NEXT{"还有下一个 IP?"}

    NEXT -->|否| SUMMARY["汇总 BatchResult"]
    NEXT -->|是| CANCEL{"已请求取消?"}
    CANCEL -->|是| STOP["后续 IP 不再启动<br/>批次 cancelled"]
    CANCEL -->|否| OPEN["factory.open(ip)<br/>创建新会话"]
    OPEN --> DEVICE["UpgradeOrchestrator.upgrade_device()"]
    DEVICE --> RESULT["记录设备结果<br/>SUCCESS / FAILED / BLOCKED<br/>STOPPED / NO_UPGRADE_REQUIRED"]
    RESULT --> CLOSE["finally: 关闭会话<br/>释放设备锁"]
    CLOSE --> STOPPED{"设备状态为 STOPPED?"}
    STOPPED -->|是| STOP
    STOPPED -->|否| NEXT

    STOP --> SUMMARY
    SUMMARY --> EXIT["退出码 0 或 1"]
```

批次语义：

- 每台设备都创建**新会话**，重新识别、重新读版本、重新解析包；
- 单台 `FAILED`/`BLOCKED` 只停止该设备，`CLOSE` 后继续下一台；
- 只有 `STOPPED`（操作员取消）会阻止后续 IP；
- 退出码是批次聚合值：全部成功/全部跳过为 `0`，任一失败/阻断/停止为 `1`，
  批次开始前的配置或资源错误为 `2`。

## 5. 单设备状态机

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> PREFLIGHT: 连接设备
    PREFLIGHT --> BLOCKED: 架构/身份/SN/机型/版本/包校验失败
    PREFLIGHT --> NO_UPGRADE_REQUIRED: 所有模块已在目标版本
    PREFLIGHT --> READY: 计划生成且至少一个模块 READY

    READY --> STOPPED: 获取锁前收到取消
    READY --> BLOCKED: 设备锁被占用
    READY --> FAILED: 锁获取异常
    READY --> UPGRADING: 获取锁成功

    UPGRADING --> FAILED: 任一模块安装失败
    UPGRADING --> STOPPED: 模块边界收到取消
    UPGRADING --> REBOOTING: 所有启用模块 INSTALLED/SKIPPED

    REBOOTING --> FAILED: 重启命令失败或等待恢复超时
    REBOOTING --> VERIFYING: 控制器重新就绪

    VERIFYING --> FAILED: 任一启用模块版本不匹配
    VERIFYING --> SUCCESS: 六类版本符合计划

    SUCCESS --> [*]
    NO_UPGRADE_REQUIRED --> [*]
    FAILED --> [*]
    BLOCKED --> [*]
    STOPPED --> [*]
```

注意：

- `NO_UPGRADE_REQUIRED` 不获取锁、不重启、不复检；
- `BLOCKED` 是“设备条件不满足/校验阻断”，`FAILED` 是“已进入流程但执行失败”；
- `STOPPED` 只表示操作员取消，不是设备故障，也不会触发自动重启。

## 6. 单设备执行时序

```mermaid
sequenceDiagram
    autonumber
    participant U as CLI/API
    participant B as BatchManager
    participant O as UpgradeOrchestrator
    participant P as PreflightService
    participant R as DeviceUpgradeRunner
    participant M as Upgrader
    participant RB as RebootService
    participant V as VerificationService
    participant S as DeviceSession

    U->>B: run(request)
    loop 按输入顺序逐台
        B->>S: open(ip)
        B->>O: upgrade_device(session)
        O->>P: build_plan(session, request)
        P->>S: connect / read_architecture
        alt 显式开启 preflight_co0
            P->>S: CO0 置高（只写可逆输出）
        end
        P->>S: read_identity
        P->>P: 校验 SN/机型/控制器/架构
        alt preflight_co0
            P->>S: CO0 低→高重开版本窗口
            P->>S: 轮询 read_versions（code 10 重试）
            P->>S: restore CO0
        else 默认只读
            P->>S: read_versions
        end
        P->>P: 按固定顺序判定 + 解析唯一包
        P-->>O: UpgradePlan

        alt 全部 SKIPPED
            O-->>B: NO_UPGRADE_REQUIRED
        else 至少一个 READY
            O->>S: acquire_upgrade_lock()
            O->>R: run(plan)
            loop 固定模块顺序
                R->>M: install(session, context, package)
                M-->>R: INSTALLED / FAILED / STOPPED
            end
            alt 模块失败或取消
                O-->>B: FAILED / STOPPED（不重启）
            else 全部成功
                O->>RB: reboot_once_and_wait()
                RB->>S: reboot + wait_until_ready()
                O->>V: verify(plan)
                V->>S: read_versions / read_strict_versions
                opt 首次 code 10 且计划含 servo/end_io
                    V->>S: CO0 置高 + 轮询重试
                    V->>S: restore CO0
                end
                V-->>O: 六类复检结果
                O->>R: cleanup_after_verification()
                O-->>B: SUCCESS / FAILED
            end
        end
        B->>S: close() / 释放设备锁
    end
    B-->>U: BatchResult
```

## 7. 计划生成：固定顺序 + 唯一包

```mermaid
flowchart LR
    CFG["配置 items<br/>只控制启停"] --> ORDER["canonical_order()<br/>Firmware → Studio → Servo<br/>→ End IO → Safe → PWR"]
    ORDER --> EACH{"逐个启用模块"}
    EACH --> CURRENT["读取当前版本<br/>目标版本来自配置"]
    CURRENT --> SAME{"当前 == 目标?"}
    SAME -->|是| SKIP["SKIPPED<br/>不安装、不触发重启"]
    SAME -->|否| MAJOR{"major 一致?"}
    MAJOR -->|否| BLOCKEND["BLOCKED<br/>抛 VersionPolicyError<br/>不生成计划"]
    MAJOR -->|是| RESOLVE{"唯一匹配包?"}
    RESOLVE -->|0 个或多个| BLOCKEND2["BLOCKED<br/>抛 PackageError<br/>不得自动挑选"]
    RESOLVE -->|恰好 1 个| READY["READY<br/>记录包路径"]

    SKIP --> REQ{"存在 READY?"}
    READY --> REQ
    REQ -->|否| NO["requires_reboot=False<br/>NO_UPGRADE_REQUIRED"]
    REQ -->|是| YES["requires_reboot=True<br/>进入写阶段"]
```

关键点：

- 目标版本只来自配置，**不从包名反推**；
- 配置只能启用/禁用模块，不能改变顺序；
- 零个或多个候选包一律阻断，不做“取最高版本”；
- `requires_reboot` 只由是否存在 `READY` 决定，不看 `SKIPPED`。

## 8. 受控预检 CO0（默认关闭）

```mermaid
flowchart TD
    A["连接设备"] --> B["read_architecture<br/>接受 aarch64 / x86_64"]
    B --> C{"common.preflight_co0<br/>显式开启?"}
    C -->|否| D["read_identity"]
    C -->|是| E["CO0 置高<br/>不使能、不运动"]
    E --> D
    D --> F["校验 SN / 机型 / 控制器 / 架构"]
    F --> G{"preflight_co0?"}
    G -->|否| H["read_versions 一次"]
    G -->|是| I["CO0 拉低再拉高<br/>重开 servo/end_io 窗口"]
    I --> J["轮询 read_versions<br/>code 10 重试，上限 30s"]
    J --> JR{"读取成功?"}
    JR -->|是| K["finally: restore CO0 原值"]
    JR -->|否| KF["finally: restore CO0 原值"]
    K --> L["按固定顺序解析唯一包"]
    K -->|恢复失败| X["BLOCKED<br/>不进入写阶段"]
    KF --> X
    H --> L
    H -->|读取失败| X
    L --> M["UpgradePlan"]

    F -->|失败| X
```

这是 `AGENTS.md` 第 2 条的**显式受控例外**：

- 只在配置文件显式设置 `common.preflight_co0=true` 时启用；
- 只写可逆数字输出 CO0，不调用 `motion_enable`/`set_mode`/`set_state`；
- 身份、版本、包校验仍然全部完成；恢复失败即阻断；
- 默认关闭，未开启时预检保持只读。

## 9. 重启后复检与 CO0 兜底

```mermaid
flowchart TD
    A["唯一一次重启<br/>reboot_once_and_wait()"] --> B["控制器重新就绪"]
    B --> C["read_versions / read_strict_versions"]
    C --> D{"读取成功?"}
    D -->|是| E["逐模块比较计划"]
    D -->|否| F{"计划含 servo/end_io<br/>且提供 CO0 控制?"}
    F -->|否| G["FAILED<br/>保留已安装模块结果"]
    F -->|是| H["CO0 置高<br/>不使能、不运动"]
    H --> I["轮询重试读取<br/>直到成功或超时"]
    I --> J{"成功?"}
    J -->|否| K["restore CO0<br/>FAILED"]
    J -->|是| L["restore CO0"]
    L --> E
    E --> M{"所有启用模块<br/>符合目标?"}
    M -->|否| N["FAILED"]
    M -->|是| O["cleanup_after_verification()"]
    O --> P["SUCCESS<br/>清理失败只记 warning"]
```

复检规则：

- 启用且需要升级的模块：必须等于目标版本；
- 正常跳过模块：记录复检版本，确认没有意外变化；
- 禁用模块：只记录当前版本；
- Studio 启用时使用 `read_strict_versions()`，Studio 读不到不能当作“无需升级”；
- Studio 安装成功后立即重启 Studio 服务并读取版本与目标版本比较：版本一致
  则先清理 `/home/uf/.UFACTORY/xarm/software-bak` 再继续后续模块；版本不一致
  停止当前设备并保留备份；启动失败只记 warning 继续后续模块，最终复检通过后
  `cleanup_after_verification()` 再幂等兜底清理；
- 首次读取因未使能返回 code 10 时，才进入 CO0 兜底；CO0 恢复原值；
- 复检失败时保留已安装模块的结果，便于判断烧写是否已经完成。

## 10. 取消与安全边界

```mermaid
flowchart LR
    SIG["Ctrl+C"] --> NOTICE["立即向 stderr 打印：<br/>等待当前步骤完成<br/>下一个安全边界停止"]
    SIG --> LOG["立即追加本次批次汇总日志<br/>独立 fd，不取 logging 锁"]
    SIG --> TOKEN["CancellationService<br/>设置取消标志"]
    TOKEN --> B1["批次循环入口"]
    TOKEN --> B2["模块边界"]
    TOKEN --> B3["重启命令下发前"]
    TOKEN --> B4["远端上传/命令的安全边界"]

    B1 --> S1["不再启动后续 IP"]
    B2 --> S2["当前模块不启动<br/>设备 STOPPED"]
    B3 --> S3["不重启控制器<br/>设备 STOPPED"]
    B4 --> S4["按已定义的安全收尾处理"]

    B5["Boot / Ymodem 传输中"] --> N1["不得强杀远端串口进程"]
    B5 --> N2["等待协议安全边界或超时恢复"]

    TOKEN --> FINAL["批次结束：batch.cancelled<br/>WARNING 记录 Ctrl+C 主动终止<br/>已处理 / 未启动设备数"]
```

取消不是设备故障：

- 第一次按键立即打印等待提示，并同步追加到本次批次汇总日志；
- 重复按键只重复提示，不强制中止；
- 批次结束写一条 `batch.cancelled`，作为日志中的最终终止记录；
- 已完成的模块不回滚；
- 不执行控制器整机重启；
- 当前设备记 `STOPPED`，不启动后续 IP；
- 若处于无法确认的 Boot/烧写状态，必须标记“需人工检查”。

## 11. 关键约束速查

| 主题 | 约束 |
|---|---|
| 写入前提 | 身份、SN、机型、控制器型号、架构、版本、包校验全部完成 |
| 唯一例外 | 显式 `preflight_co0`，只写可逆 CO0，不使能、不运动，必须恢复 |
| 模块顺序 | Firmware → Studio → Servo → End IO → Safe → PWR |
| 批次并发 | 严禁并发；逐台串行 |
| 关节烧写 | 逐轴，同一时间只允许一个轴 |
| 重试 | 驱动烧写由 `common.retry` 控制：失败后重新执行 `flash.py` 最多 `retry` 次（总尝试 `retry+1`）；前 3 次软重启、第 4 次起硬重启 |
| 重启 | 全部启用模块成功/跳过后最多一次；全部跳过不重启 |
| 失败 | 停止当前设备，不自动重启；继续下一台 |
| 取消 | 只在安全边界处理；不杀 Boot/Ymodem |
| 重跑 | 重新连接、重新识别、重新读版本、重新解析包 |
| 退出码 | `0` 成功/全部跳过；`1` 失败/阻断/停止；`2` 配置或资源错误 |

## 12. 阅读顺序

1. `README.md`：范围、安全要求和快速开始；
2. 本文 §2–§4：分层、代码组织、批次流程；
3. 本文 §5–§7：单设备状态机、时序、计划生成；
4. 本文 §8–§10：CO0 预检、重启后复检、取消边界；
5. `docs/UPGRADE_FLOW.md`：完整流程与退出码约定；
6. `docs/ARCHITECTURE_DIAGRAMS.md`、`docs/MODULES.md`、`docs/DRIVER_FLASH.md`、`docs/CONFIGURATION.md`：静态视图、模块接口、烧写协议与配置规范。
