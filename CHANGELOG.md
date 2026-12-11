# CHANGELOG

## v2.16 — 2026-12-11

主题：新增用户主动重启控制器的 `--reboot` 命令。

### 变更

- 新增 CLI `--reboot`：逐台连接、校验架构/身份/SN/机型/控制器/版本，
  获取设备锁后下发唯一一次 `sudo reboot`，并在 `reboot_wait_s` 内等待
  SSH / Studio / SDK 重新可达。
- `--reboot` 与 `--check` 互斥；必须显式提供 `--ip` 或 `--ip-file`，
  不会隐式重启默认 IP 文件。
- 新增 `api.reboot_controllers()` 与 `application/reboot_command.py`；
  结果模型为 `DeviceRebootResult` / `RebootCommandResult`。单台失败不阻止
  后续设备；取消按安全边界处理。
- 不解析或校验升级包：本命令不安装任何内容；除包校验外，其余设备门禁与
  升级预检一致。
- CLI 输出逐台 `READY` / `NOT READY` 与等待耗时；退出码：全部可达 `0`，
  任一失败/未就绪/取消 `1`，参数或配置错误 `2`。

### 兼容性

- 新增 CLI 参数与 API；现有升级路径、配置格式和退出码语义不变。
- `--reboot` 不读取本地包，因此可在包目录不完整的机器上使用。

### 验证

```text
ruff / ruff format / mypy                     通过
pytest（全量，1184 项）                       通过
```

## v2.15 — 2026-12-11

主题：移除两个安全例外的 CLI 临时开关。

### 变更（破坏性）

- 删除主 CLI 的 `--allow-arm-model` 与 `--allow-preflight-co0`。两项能力
  仍然保留，但只能通过配置文件显式开启：
  `[common] allow_arm_models = ...` 与 `[common] preflight_co0 = true`。
  安全例外必须落在可审计的配置文件里，而不是一次性的命令行历史。
- 诊断脚本自己的同名参数不受影响：
  `scripts/hardware_smoke.py --allow-arm-model`、
  `scripts/hardware_end_io_upgrade.py` / `hardware_servo_full_upgrade.py`
  的 `--allow-preflight-co0` 保留。
- 文档与测试同步：删除两个 CLI 开关的行为测试，新增“旧开关被 argparse
  拒绝（退出码 2）”测试；更新 `CONFIGURATION.md`、`UPGRADE_FLOW.md`、
  `PROJECT_MAP.md`、`README.md`、`AGENTS.md`、`HARDWARE_TESTS.md`。

### 兼容性

- 旧命令 `--allow-arm-model` / `--allow-preflight-co0` 现在以退出码 `2`
  失败（argparse 未知参数），不会静默忽略。
- 配置文件方式与 `run_upgrade()` API 契约不变；退出码语义不变。

### 验证

```text
ruff / ruff format / mypy                     通过
pytest（全量，1170 项）                       通过
```

## v2.14 — 2026-12-11

主题：Ctrl+C 提示进入日志，并记录批次终止原因。

### 变更

- Ctrl+C 的即时提示除 stderr 外，同步以 WARNING 追加到 `upgrade.log`。
  写入使用独立文件描述符（open/write/close），不经过 logging handler，
  避免信号正好打断日志写入时死锁，也不长期持有 fd 影响日志轮转。
- 批次结束时新增 `batch.cancelled` 记录：明确写出升级由操作员按 Ctrl+C
  （或调用方取消）主动终止，以及已处理/未启动设备数；这是日志的最后一条。
- `CancellationCheck` 协议增加 `reason`，供最终终止记录使用。
- `LoggingRun` 新增 `log_signal()`；CLI 通过
  `CancellationService(log=run.log_signal)` 接线。

### 兼容性

- 取消语义、安全边界与退出码不变；新增的只是日志记录与控制台提示。
- 自定义 `CancellationCheck` 实现需要补 `reason` 属性。

### 验证

```text
pytest（全量，1171 项）                       通过
ruff / ruff format / mypy                     通过
手工验证 upgrade.log 含 [Ctrl+C] WARNING 行   通过
```

## v2.13 — 2026-12-11

主题：作为 Python SDK 使用。

### 变更

- 导入 `xarm_upgrader` 不再设置 `sys.dont_write_bytecode`；该进程级副作用
  只保留在 `upgrade.py` 与 `python -m xarm_upgrader` 的入口，避免宿主项目
  导入 SDK 后被意外关闭字节码缓存。
- 新增 `examples/library_usage.py`：演示安装方式、加载配置、`--check`、
  `run_upgrade()`、宿主取消令牌、Ctrl+C 处理器、结果检查与退出码映射。
- README 增加“作为 Python SDK 使用”小节。

### 兼容性

- `run_upgrade()`、`BatchResult`、`UpgradeAbort` 与退出码契约不变。
- 唯一行为变化：导入包不再修改解释器全局设置；工具自身 CLI 入口仍禁止
  在源码树写字节码。

### 验证

```text
ruff check examples/library_usage.py          通过
mypy examples/library_usage.py                通过
pytest（全量，1169 项）                       通过
```

## v2.12 — 2026-12-11

主题：Ctrl+C 即时反馈。

### 变更

- `CancellationService` 的 SIGINT 处理器在设置取消标志的同时，立即向
  stderr 输出等待提示：当前步骤会继续完成，工具在下一个安全边界停止；
  远端烧写与 Boot/Ymodem 传输不会被客户端中断。
- 重复按下 Ctrl+C 只提示“仍在等待下一个安全边界”，不升级为强制中止，
  仍不抛 `KeyboardInterrupt`。
- 提示使用 `os.write` 绕过 Python 流锁，避免信号正好打断日志写入时死锁；
  没有 `fileno` 的流（测试或调用方替换的 `sys.stderr`）退回 `print`。

### 兼容性

- 取消语义、安全边界与退出码（`STOPPED` → `1`）不变，新增的只是即时
  控制台提示。
- 库调用方可用 `CancellationService(notify=...)` 注入自己的提示实现。

### 验证

```text
pytest tests/unit/test_cancellation_service.py tests/integration/test_cli.py
pytest（全量，1169 项）
```

## v2.11 — 2026-12-11

主题：架构审查后的结构收敛（去重、单一事实来源、依赖方向修正）。

### 变更

- **架构门禁合并**：删除 `devices/xarm_controller/session.py` 中重复的
  `uname -m` 解析与 18330 交叉校验，会话改为调用
  `architecture.read_architecture()`；同一条安全规则只保留一个实现。
- **板号单表**：新增 `upgrades/drivers/board.py::BOARD_SPECS`（板号 →
  模块 → 远端 BIN → 是否需要 IO 版本）；`flash_tool.py` 删除
  `REMOTE_BIN_BY_BOARD` / `ITEM_BY_BOARD` 与 `board_id == 9` 字面量。
- **驱动升级器合并**：删除 `drivers/{servo,end_io,safe,pwr}/` 四个包，
  四个升级器合并到 `drivers/upgraders.py`；脚本改从 `drivers.board`
  导入板号常量。
- **进度端口上移**：`application/progress.py` 移到包根 `progress.py`
  （跨层共享模块）；`devices/` 与 `upgrades/` 不再反向 import
  `application`。
- **Studio WebSocket 拆分**：`version_reader.py` 只保留读取范围/严格策略；
  握手、帧解析与 `get_studio_info` 移到 `studio_ws.py`。
- **脚本报告投影收拢**：新增 `probes/report.py`（`plan_summary` /
  `batch_summary` / `versions_dict` / `version_text` / `identity_dict` /
  `plan_item_dict`）。13 个脚本删除本地副本，改用共享投影；各脚本既有
  JSON 形状通过关键字参数保留。
- **脚本会话工厂统一**：9 个脚本删除各自的 `SessionFactory` Protocol，
  改用 `application.ports.DeviceFactory`。
- **组合根复用**：`api._build_batch_manager` 公开为
  `api.build_batch_manager`；`hardware_all_skipped.py` 不再复制生产组件
  装配。
- **升级器接口去重**：删除 `domain/ports.py::ModuleInstaller` 协议，
  `DeviceUpgradeRunner` 直接依赖 `upgrades.base.BaseUpgrader`；两者原本
  声明完全相同的 `item` / `install` / `cleanup_after_verification`。
- **删除零调用方代码**：`domain/policies/states.py`（转换表）、
  `PendingDeviceFactory`、`NotPortedUpgrader`、
  `UpgradeNotImplementedError` / `ErrorCode.NOT_IMPLEMENTED`、
  `infrastructure/filesystem/archive.py` 及其测试。
  `infrastructure/serial/crc16.py` 保留（已与旧项目穷举比对，作为显式
  未接线扩展点）。
- **文档同步**：新增 `docs/ARCHITECTURE_DIAGRAMS.md`（C4 上下文与容器、
  依赖矩阵、组合根装配、驱动烧写数据流、窄会话协议、最终目录结构）；
  修正 `HARDWARE_TESTS.md` 的旧组合根名称、`TASKS.md` 的旧身份函数名和
  `ARCHITECTURE.md` 的脚本数量描述。

### 兼容性

- 18330 与 `uname -m` 矛盾时，错误码由 `DEVICE_IDENTITY_INVALID` 变为
  `ARCHITECTURE_MISMATCH`（`ArchitectureMismatchError` 仍是
  `DeviceIdentityError` 子类，捕获关系与退出码不变）。
- 诊断脚本的 JSON 形状保持不变；新增共享投影只替换实现，不改变键。
- 删除的类型此前只有测试或占位调用方；注册表测试改为断言具体升级器类型。

### 验证

```text
ruff check .                   通过（原 2 处 E501 已修复）
ruff format --check .          通过
mypy src                       通过
pytest                         通过（1167 项）
```

## v2.10 — 2026-12-11

主题：hardware 脚本的 probe 记录、错误映射、会话关闭与 boot_id 读取收敛到单一 module。

### 变更

- 新增 `probes/runner.py`：`Step` / `run_step` / `skipped_step` /
  `error_details` / `close_session` / `read_boot_id` / `ForwardingSession`。
- 20 个诊断脚本删除各自的 `Step`、`_error`、`_close_session`、
  `_read_boot_id`、`_step` 副本，改为从 `probes.runner` 导入；只保留
  报告结构、退出码与探测流程。
- 只覆盖个别方法的会话包装改为继承 `ForwardingSession`，不再重复
  `__init__` 与 `__getattr__`。
- 关闭失败的 `close` 步骤统一为 `required=False`；
  `hardware_post_reboot_verify` 保留成功关闭步骤 `required=False` 的原语义。

### 兼容性

- 诊断脚本 JSON 的 step 形状统一为
  `name / ok / required / skipped / duration_s / detail / error`。原先缺少
  这些键的脚本会新增键（纯增量）；退出码判定不变。
- `run_step` 比部分脚本原来的 `_step` 多记录 `duration_s`；`serialize`
  抛异常时返回 `SERIALIZATION_ERROR` 步骤，而不是向上抛出。

### 验证

```text
ruff check src tests           通过
ruff check scripts             仅 2 处既有 E501
mypy src                       通过
pytest                         通过（1184 项）
```

## v2.09 — 2026-12-11

主题：版本读取的范围与严格策略收敛到单一 module。

### 变更

- `XArmControllerVersionReader.read()` 新增 `strict` 参数。`strict=True`
  时任何被降级为 warning 的读取失败（当前为 Studio）抛 `DeviceReadError`；
  预检与复检共用同一个读取 seam 和同一个错误族。
- 删除只被测试调用的 `XArmControllerVersionReader.read_strict()`。
- `XArmControllerSession.read_versions()` / `read_strict_versions()` 退化为
  同一读取调用的两个委托；严格策略不再在 session 内重复实现。
- 会话注入的 `version_reader` 需要接受 `strict` 关键字参数；测试替身已同步。
- 两处 `wait_until_ready` 单元测试改为显式替换 `tcp_port_open`，不再探测
  真实设备的 22 / 18333 端口。

### 兼容性

- 严格读取失败的错误类型由 `VerificationError` 统一为 `DeviceReadError`。
  生产路径原本就是 `DeviceReadError`，实际错误码不变；只有直接调用 reader
  严格模式的代码会看到异常类型变化。
- `read_strict()` 已删除；仓库外代码应改用 `read(strict=True)`。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过
pytest                        通过
```

## v2.08 — 2026-12-11

主题：包校验收敛为单一 module，本地预检与设备感知解析共用规则。

### 变更

- 新增 `upgrades/package_validation.py`：`PackageValidator` 同时提供
  `validate()`（device-free）与 `resolve()`（device-aware）；本地预检和
  计划装配不再各自实现固件 / Studio 内容校验。
- SHA256 统一到 `upgrades/package_rules.sha256_of`；`resolver.py`、
  `local_validation.py` 与 `drivers/package_rules.py` 中的重复实现全部删除。
- 内容错误的词汇收敛：固件 / Studio 的版本不一致、Studio 自述版本不可解析
  在两种 scope 下都抛 `ResourceValidationError`；没有候选、多个候选、
  目标版本不可解析仍抛 `PackageResolutionError`。
- `Package` 新增可选 `inspection: PackageInspection`；计划阶段把固件
  controller binary / member count 与 Studio key-file sizes 交给安装阶段。
- `StudioInstaller` 优先使用 `package.inspection`，只有直接构造的、未经
  计划校验的包才回退到 `read_package_info`，消除生产路径的第二次归档扫描。
- 旧导入路径 `upgrades.resolver` 与 `upgrades.local_validation` 已删除；
  仓库内脚本、测试与文档全部改用 `PackageValidator`。

### 兼容性

- Studio 自述版本不一致 / 不可解析的错误类型由 `PackageResolutionError`
  改为 `ResourceValidationError`；这是内容问题，与本地 `--check` 一致。
  依赖旧错误码匹配的自动化需要同步调整。
- `upgrades.resolver` / `upgrades.local_validation` 不再存在；仓库外脚本
  若仍导入这两个路径，需要改为 `upgrades.package_validation`。
- `Package` 新增字段有默认值，既有位置参数构造不受影响。
- 直接构造 `Package`（测试、脚本）的调用方仍由安装器自行校验归档。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过
pytest                        通过（Git Bash 环境）
```

## v2.07 — 2026-12-11

主题：单设备生命周期收敛阶段边界与 abort 映射。

### 变更

- `UpgradeOrchestrator` 内部新增 `_DeviceRun` 状态与 `_phase` / `_fail` /
  `_raise_result` 单一路径：每个阶段的 `UpgradeAbort` 都在同一处记录
  WARNING、选择模块结果投影并构建设备失败结果；阶段体只做本阶段操作。
- 预检、加锁、模块、重启、复检五个阶段的 `failure_device` 调用不再各自
  重复；未计划 / 未开始 / 已运行 / 已复检四种模块投影由调用方传入的
  projection 决定。
- 预检取消（写锁前）仍保留独立的 `stage.cancelled` 事件，不创建设备锁。
- 新增两个测试：加锁阶段取消、模块执行器直接抛取消，均验证 `STOPPED`、
  不重启、模块保持 `PENDING`。

### 兼容性

- 设备状态、错误码、退出码、`InstallReport` / `DeviceUpgradeResult` 字段与
  既有日志事件均未改变。
- 这是 `UpgradeOrchestrator` 的内部重构，`upgrade_device()` 接口不变。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过
pytest                        通过（Git Bash 环境）
```

## v2.06 — 2026-12-11

主题：progress 边界收敛，删除 Application / Infrastructure 的重复日志适配器。

### 变更

- 删除 `application/progress.py` 中的 `_LoggingProgressLogger`。默认
  `DEFAULT_PROGRESS_REPORTER` 现在延迟导入并复用 Infrastructure 的
  `LoggingProgressReporter` / `LoggingProgressLogger`，不再维护第二份
  `emit` / `debug` / `info` / `warning` / `error` 实现。
- 可观测行为不变：默认 reporter 仍通过 `progress_logger(ip, module)` 写入
  `[时间][级别][IP][模块]`；文本 renderer、级别策略、脱敏规则与日志落点
  均未改变。
- 新增测试：默认 reporter 返回 Infrastructure 的单一适配器；
  `test_default_reporter_delegates_to_the_infrastructure_logger` 继续固定
  IP/模块上下文与参数透传。

### 兼容性

- `ProgressEvent`、`ProgressLogger`、`ProgressReporter`、
  `TextProgressRenderer` 的位置与签名未变；`_LoggingProgressLogger` 是
  私有实现，删除不影响外部。
- 默认 reporter 仍是惰性导入 Infrastructure；导入
  `application.progress` 本身不会带上 Infrastructure 依赖。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过
pytest                        通过（Git Bash 环境）
```

## v2.05 — 2026-12-11

主题：Studio 安装收拢为单一 transaction module（纯结构收敛，不改远端行为）。

### 变更

- 新增 `upgrades/studio/layout.py`，集中 Studio 远端布局与关键文件清单：
  `REMOTE_*` 路径、内层前缀、四个 `KEY_FILES`。`package.py` 与
  `installer.py` 都从它取，避免两处维护。
- `StudioInstaller` 的复检后清理接口从公开的 `cleanup_backup()` 收拢为
  `after_verification() -> tuple[InstallStep, ...]`；`StudioUpgrader` 只做
  转交。步骤名仍为 `cleanup_backup`，报告与日志文本不变。
- `upgrades/studio/__init__.py` 只暴露 `StudioUpgrader`、
  `StudioPackageInfo`、`read_package_info`；`StudioInstaller` 与
  `INSTALL_SCRIPT` 改为 module 内部实现。
- 新增 `tests/unit/test_studio_layout.py`，固定 `KEY_FILES` 与逐字安装脚本
  中的关键文件路径 / 日志路径一致；`test_studio_upgrader.py` 增加 cleanup
  转交测试。

### 兼容性

- 远端命令、安装 / 回滚 / 备份顺序、`InstallReport` 步骤名、日志文本与
  退出码均未改变。
- `StudioInstaller.cleanup_backup()` 是内部接口，已更名为
  `after_verification()`；仓库内调用点与测试已同步。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过
pytest                        通过（Git Bash 环境）
```

## v2.04 — 2026-12-10

主题：Studio 检测到残留 `software-bak` 时不再阻断安装。

### 变更

- `StudioInstaller` 安装前检测到 `software-bak` 时，不再返回
  `STUDIO_BACKUP_EXISTS` 中止，只记一条 WARNING，然后按原流程继续安装。
- 残留目录保持原状，不删除、不改名；成功路径的 `cleanup_backup()` 仍会在
  重启复检通过后删除 `software-bak`。
- 无法读取远端备份状态（`test -e` 失败）时仍中止，返回
  `REMOTE_COMMAND_FAILED`，不上传包、不移动 `software`。
- `STUDIO_BACKUP_EXISTS` 不再由 `StudioInstaller` 发出；枚举值保留，避免
  外部按错误码匹配的代码失效。

### 兼容性

- 安装流程、结果模型与退出码不变；新增一条残留备份 WARNING。
- 已知行为：残留备份存在时，`mv software software-bak` 会把本轮 `software`
  移进旧备份目录。成功时整个 `software-bak` 会被清理；失败回滚时恢复的
  是旧备份目录（其中含刚移入的 `software`），而不是本轮刚移走的目录。
  若需要严格回滚，应在升级前人工清理 `software-bak`。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过
pytest                        通过（Git Bash 环境）
```

## v2.03 — 2026-12-10

主题：日志生命周期改为显式句柄，不再全局 `configure_logging`。

### 变更

- 删除 `configure_logging()`，新增 `logging_run()` 与 `LoggingRun`：
  句柄拥有本次运行创建的 handler，`close()` / `with` 退出时移除并关闭，
  并恢复 logger 与 paramiko 的级别；可重复关闭。
- `logging_run()` 不再替换已有的 handler，也不再修改 `propagate`；重复运行
  或库调用方自己的 handler 不会被覆盖。
- `LoggingRun.reporter` 暴露绑定同一 logger 的 `LoggingProgressReporter`；
  该 reporter 现在也接受显式 `logger`。
- `run_upgrade()` 新增可选 `reporter` 参数；CLI 在 `with logging_run(...)`
  中把 `run.reporter` 注入整条调用链。
- `scripts/hardware_preflight_co0.py`、`scripts/hardware_post_reboot_verify.py`、
  `scripts/recover_with_assumed_versions.py` 改用 `with logging_run(...)`。
- 测试新增：句柄只移除自己的 handler、恢复级别、不修改 propagate、重复
  关闭幂等。

### 兼容性

- `configure_logging()` 是内部基础设施函数，仓库内调用点已全部迁移；
  CLI/API 的日志格式、文件位置、退出码与结果模型未改变。
- `run_upgrade(reporter=...)` 是向后兼容的可选参数。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（105 source files）
pytest                        1160 passed（Git Bash 环境）
```

## v2.02 — 2026-12-10

主题：主链路日志改为结构化事件 + 统一 renderer，测试可断言字段。

### 变更

- 新增 `application.progress.ProgressEvent`：主链路用 `name`（如
  `module.failed`）、`stage`、`item`、`index/total`、`duration_s`、
  `attempts`、`error_code`、`state` 等字段表达进度，不再由调用点拼句子。
- 新增 `ProgressRenderer` 协议与 `TextProgressRenderer`；所有主链路文本只
  由 renderer 生成，输出与 v2.01 保持一致。`render_progress_event()` 供测试
  与收集器复用。
- `ProgressLogger` 新增 `emit(event)`；`LoggingProgressReporter` 接受可选
  `renderer`，为将来的 JSON 审计 renderer 留出位置。
- 迁移范围：`BatchManager`（批次/设备开始结束）、`UpgradeOrchestrator`
  （阶段、计划、锁、重启、复检、清理）、`DeviceUpgradeRunner`（模块生命周期）、
  `VerificationService`（模块复检结果）。installer 内部自由文本日志不变。
- 测试可用 `RecordingProgressReporter.events` 直接断言
  `item/index/total/stage/error_code`，不再依赖英文散文。

### 兼容性

- 迁移事件的文本与原有格式一致；CLI 输出、结果模型与设备行为未改变。
- 尚未提供 JSON renderer；需要时在组合根向 `LoggingProgressReporter`
  传入另一个 `ProgressRenderer` 即可。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（105 source files）
pytest                        1159 passed（Git Bash 环境）
```

## v2.01 — 2026-12-10

主题：统一失败日志的发出策略——阶段 WARNING，设备级唯一 ERROR。

### 变更

- `UpgradeOrchestrator` 的阶段中止（预检 / 加锁 / 模块 / 重启 / 复检）
  统一记 WARNING，不再各打一条 ERROR；`_log_abort` 保留错误码与原因。
- 重启未就绪、复检版本不匹配由 ERROR 降为 WARNING。
- `VerificationService` 的模块级复检失败由 ERROR 降为 WARNING。
- `ControllerFlashTool` 的工具准备失败与逐板烧写失败由 ERROR 降为 WARNING；
  失败原因仍写入 `InstallReport` / `FlashSession`。
- `StudioInstaller` 的回滚失败由 ERROR 降为 WARNING；回滚失败仍会拼进
  安装报告 reason，并出现在批次层的设备 ERROR 中。
- 默认级别下唯一的 ERROR 仍由 `BatchManager._log_device_result()` 按最终
  `DeviceUpgradeResult` 输出；取消/失败设备各只有一条。

### 兼容性

- 只改变日志级别，不改变设备状态、结果模型、异常码或退出码。
- 控制台上失败诊断从多条 ERROR 变为“阶段 WARNING + 一条设备 ERROR”，
  文件日志仍保留全部阶段信息。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（105 source files）
pytest                        1155 passed（Git Bash 环境）
```

## v2.00 — 2026-12-10

主题：把进度日志收敛到可注入的 `ProgressReporter` 端口。

### 变更

- 新增 `application/progress.py`：`ProgressReporter.for_device(ip, module)`
  返回窄的 `ProgressLogger`（debug/info/warning/error）；同时提供
  `NullProgressReporter` / `NULL_PROGRESS_REPORTER` 与默认实现
  `DEFAULT_PROGRESS_REPORTER`。默认实现在首次使用时才延迟导入
  `infrastructure.logging`，既有输出行为不变。
- 新增 `infrastructure.logging.LoggingProgressReporter` /
  `LoggingProgressLogger`，把端口调用转给 `DeviceLoggerAdapter`。
- `BatchManager`、`UpgradeOrchestrator`、`DeviceUpgradeRunner`、
  `PreflightService`、`DeviceSnapshotReader`、`PlanAssembler`、
  `RebootService`、`VerificationService`、`XArmControllerFactory` /
  `XArmControllerSession`、`ControllerFlashTool`、`FirmwareInstaller`、
  `StudioInstaller` 与 `create_upgraders()` 均接受 `reporter` 参数。
- 组合根 `api.py` 显式构造 `LoggingProgressReporter` 并注入全部协作者；
  Application / Device / Upgrade 层不再导入 `infrastructure.logging`。
- 测试新增 `tests/support.RecordingProgressReporter`，可在不配置全局
  logging 的情况下断言进度消息；`test_device_session` 改为注入记录器。

### 兼容性

- 所有新增构造参数均为带默认值的关键字参数；原有调用方式（含 scripts）
  行为不变。
- CLI / API 输出格式、结果模型与设备行为未改变。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（105 source files）
pytest                        1149 passed（Git Bash 环境）
```

## v1.99 — 2026-12-10

主题：把报告与计划里已算好的诊断信息投影进日志。

### 变更

- 新增 `application/report_projection.py`，集中决定日志文本：
  `package_selection_line()` 输出包路径、大小与 SHA256；`plan_note_lines()`
  输出计划 notes；`install_report_lines()` 输出安装步骤（name / exit_status /
  succeeded / message）、`failure_step` 与报告 warnings。
- `PlanAssembler`：`package selected` 行补充大小与 SHA256，并逐条记录
  `plan.notes`（固件包成员、Studio 关键文件、驱动精确版本匹配等）。
- `DeviceUpgradeRunner`：模块结束后逐条记录 `InstallReport.steps`、
  `failure_step` 与 warnings；`output_tail` 仍单独输出。
- `XArmControllerSession.read_versions()`：不再静默丢弃 Studio 非严格读取的
  `VersionReadResult.warnings`，改为 WARNING 日志。
- `XArmControllerSession.wait_until_ready()`：记录
  `ReconnectReport.attempts` 与 `failed_probe`；失败时输出最后失败的探测阶段，
  多次尝试后成功也记录一条 INFO。

### 兼容性

- 仅新增日志与一个 Application 投影模块；没有修改结果模型、CLI 输出或设备行为。
- 日志量增加：每个模块新增其安装步骤行（驱动板最多 3 + 板数行）。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（104 source files）
pytest                        1145 passed（Git Bash 环境）
```

## v1.98 — 2026-12-10

主题：记录设备端脚本输出尾部，完善升级日志。

### 变更

- `InstallReport` 与 `ModuleResult` 新增 `output_tail`：保存远端脚本输出
  最后 20 行（非空、已脱敏），只用于诊断，不参与成功判定。
- 新增 `infrastructure/ssh/output.py::collect_output_tail()`，统一
  stdout/stderr/远端日志的截断与脱敏规则（最多 20 行、单行最多 500 字符）；
  `flash_tool` 改用该实现。
- 固件安装：执行脚本后读取远端 `/home/uf/install_firmware.log` 尾部，与
  命令 stdout/stderr 合并写入报告；读取失败只记 WARNING，不覆盖安装结果。
  安装脚本失败时同样保留日志尾部。
- Studio 安装：执行脚本后读取远端 `/home/uf/install_studio.log` 尾部，与
  命令 stdout/stderr 合并写入报告；回滚失败时仍保留安装阶段输出。
- 驱动板：把每块板的 `flash.py` 输出尾部按 `board N: ...` 汇总进
  `InstallReport.output_tail`。
- `DeviceUpgradeRunner` 在模块结束后逐行记录设备输出
  （`device output (last N non-empty line(s))` + `  | ...`），成功和失败
  都记录。
- `UpgradeOrchestrator` 在复检通过后把安装阶段记录的 `output_tail` 合并
  回复检重建的 `ModuleResult`，避免成功设备丢失输出。
- `PlanAssembler` 在计划阶段为每个 READY 模块记录
  `package selected: <path>`（含模块上下文），预览与生产批次都能看到实际
  选中的包路径。

### 兼容性

- 新增字段均带默认值，现有 `InstallReport` / `ModuleResult` 构造与
  dataclass 相等性不受影响。
- 日志新增设备输出行（INFO）；输出内容先脱敏并限制为 20 行。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（103 source files）
pytest                        1137 passed（Git Bash 环境）
```

## v1.97 — 2026-12-10

主题：让升级计划真正不可变，并删除计划模型上的死字段。

### 变更

- `domain/models/upgrade.py`：`UpgradeItem` 与 `UpgradePlan` 改为
  `frozen=True`。计划生成后不得回写；执行结果由 `application.models.ModuleRun`
  与 `domain.models.results.ModuleResult` 记录。
- 删除 `UpgradeItem.report`：升级器的 `InstallReport` 只由 `ModuleRun`
  携带，计划项从未写入该字段。
- 删除 `UpgradePlan.item_for()`：生产代码没有调用方；测试改用本地查询。
- `upgrades/resolver.py`：删除 `ResolvedPackage.declared_version`（始终等于
  `package.version`）与未被引用的 `CONTENT_VERIFIED_ITEMS`。
- 新增不可变性回归测试：修改计划或其模块项必须抛
  `dataclasses.FrozenInstanceError`。

### 兼容性

- `UpgradeItem` / `UpgradePlan` 现在是冻结 dataclass；任何依赖回写计划项的
  代码必须在运行结果里记录，而不是修改计划。
- `ResolvedPackage.declared_version` 与 `CONTENT_VERIFIED_ITEMS` 已移除；
  读取包版本请用 `resolved.package.version`。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（102 source files）
pytest                        1123 passed（Git Bash 环境）
```

## v1.96 — 2026-12-10

主题：版本读取按启用模块收窄，避免无关模块的 code 10 阻断升级。

### 变更

- `XArmControllerVersionReader` 新增 `items` 读取范围：只读取已启用模块的
  版本；`None` 仍读取全部六类，既有直接调用方行为不变。Servo/End IO 未启用
  时不再调用 `get_servo_version` / `get_tgpio_version`，设备处于 state=4
  （未使能/急停）返回的 code 10 不再成为 Safe/PWR 等模块的前置条件。
- `XArmControllerSession` 新增 `version_items`；`XArmControllerFactory.open()`
  传入 `config.common.enabled_items`。预检与重启后复检共用同一范围。
- `scripts/hardware_safe_pwr_upgrade.py`：Safe/PWR 的预检与复检只读
  safe/pwr 版本，关节/末端版本不再是门禁；同步更新脚本说明与报告 notes。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（102 source files）
pytest（受影响用例）           138 passed
pytest                        1108 passed；8 个既有环境失败（WSL bash 无法打开
                              Windows 临时路径下的安装 .sh，与本次改动无关）
```

## v1.95 — 2026-12-10

主题：统一“失败/取消 → 设备结果”的映射。

### 变更

- `domain/exceptions.py`：新增公共基类 `UpgradeAbort`；`UpgradeError` 与
  `UpgradeCancelled` 改为**互不继承**的兄弟类。取消不再可能被
  `except UpgradeError` 按捕获顺序误判为设备失败，也不会在 CO0 版本窗口
  或复检的 `UpgradeError` 重试路径中被反复重试。
- 新增 `application/failure_policy.py`：`FailurePhase` 与
  `device_state_for_failure()`，按设备生命周期阶段映射状态；取消永远优先
  映射为 `STOPPED`。
- `application/result_service.py`：新增 `failure_device()` 作为唯一映射入口；
  移除 `failed_device` / `stopped_device` / `blocked_device` /
  `device_for_error`。
- `UpgradeOrchestrator` 与 `BatchManager` 改用同一入口，删除成对的
  `except UpgradeCancelled` / `except UpgradeError`。锁或模块阶段中止时会
  补齐计划中的未执行模块（`PENDING` / `SKIPPED`）。
- `DeviceUpgradeRun.failure`、`exit_code_for_error()` 与 CLI 顶层捕获改为
  `UpgradeAbort`。

### 兼容性

- `UpgradeCancelled` 不再是 `UpgradeError` 子类。捕获取消请用
  `UpgradeCancelled`，需要同时处理失败与取消时用 `UpgradeAbort`；
  `UpgradeError` 仍只表示真实失败。
- 复检期间取消映射为 `STOPPED`，并保留已执行的模块结果；复检通过后的
  清理期间取消只记批次/设备警告，设备仍为 `SUCCESS`。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（102 source files）
pytest                        1109 passed（Git Bash 环境）
```

## v1.94 — 2026-12-10

主题：收窄并集中端口。

### 变更

- `domain/ports.py`：`DeviceSession` 拆成 `DeviceConnection`、
  `DeviceIdentityReader`、`DeviceVersionReader`、`MotorStateReader`、
  `DeviceRemoteOperations`、`DeviceRebootControl`、`UpgradeLockOwner`、
  `VerificationOutputProvider`；`DeviceSession` 仍组合全部能力，并新增
  `PreflightSession`、`VersionReadSession`、`RebootableSession` 供窄依赖使用。
- `verification_output` 进入协议：`DeviceSnapshotReader` 与
  `UpgradeOrchestrator` 不再用 `getattr` 探测，可直接访问类型化属性。
- 新增 `ModuleInstaller` 协议；`DeviceUpgradeRunner` 从依赖
  `upgrades.base.BaseUpgrader` 改为依赖 Domain 端口。
- 新增 `application/ports.py::DeviceFactory`；`BatchManager`、`api.py` 与硬件
  脚本改从 Application 端口导入。`devices/device_factory.py` 只保留具体工厂。
- `DeviceSnapshotReader`、`VerificationService`、`RebootService` 改为依赖
  `PreflightSession` / `VersionReadSession` / `RebootableSession`，并直接使用
  `session.ip`。
- 测试 fake 补齐 `ip` / `verification_output`。

### 兼容性

- `devices.device_factory.DeviceFactory` 已移除；类型/协议改从
  `xarm_upgrader.application.ports` 导入。运行时工厂类
  `XArmControllerFactory` / `PendingDeviceFactory` 不变。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（101 source files）
pytest                        1089 passed（Git Bash 环境）
```

## v1.93 — 2026-12-10

主题：把架构识别与支持范围策略移回 Domain。

### 变更

- 新增 `domain/policies/architecture.py`：`parse_uname_machine()`、
  `ensure_supported_architecture()` 与 `UNAME_TO_ARCHITECTURE`。
- `devices/xarm_controller/architecture.py` 只保留 `UNAME_COMMAND` 与
  `read_architecture()`（执行 `uname -m`、18330 单向交叉校验）；为兼容
  既有导入仍 re-export 纯策略函数。
- `application/device_snapshot_reader.py` 改为从
  `domain.policies.architecture` 导入；Application 不再为了架构策略
  import 设备适配层。
- `devices/xarm_controller/session.py` 的 `parse_uname_machine` 改为从
  Domain 导入。
- 测试拆分：新增 `tests/unit/test_architecture_policy.py` 覆盖纯规则；
  `test_xarm_controller_architecture.py` 只保留适配层 `read_architecture`
  与 18330 交叉校验。
- `docs/PROJECT_MAP.md` 的策略节点加入 `architecture`。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（100 source files）
pytest                        1089 passed（Git Bash 环境）
```

## v1.92 — 2026-12-10

主题：正式支持 XF1305 / XI1305 / XS1305 + DG1000。

### 变更

- `domain/policies/identity.py`：`SUPPORTED_UPGRADE_ARM_MODEL`（仅 XS1305）
  改为 `SUPPORTED_UPGRADE_ARM_MODELS`（XF1305 / XI1305 / XS1305）；
  `ensure_upgrade_supported()` 对三者均放行，控制器仍要求 DG1000。
- `allow_arm_models` 降级为**未来机型预留**：对 XF/XI/XS 不再必要，也不再
  产生“临时例外”计划警告；配置项与 CLI `--allow-arm-model` 保留兼容。
- 更新 `ArmModel` 文档、配置/CLI 说明、README、`UPGRADE_FLOW`、`MODULES`、
  `TESTING`、`CONFIGURATION`、`HARDWARE_TESTS`、`protocol-confirmation`
  的支持矩阵与门禁描述。
- `scripts/hardware_co0_enable_probe.py` 不再只认 XS1305；
  `scripts/hardware_smoke.py` 的 `--allow-arm-model` 帮助文本同步更新。
- 测试：`test_identity.py` 参数化验证三种机型；`test_build_plan.py` 验证
  三种机型无需 `allow_arm_models` 即可生成 READY 计划；移除旧的 XF/XI 阻断断言。

### 支持依据

- XS1305、XI1305 已有既有真机记录（见 `docs/HARDWARE_TESTS.md`）；
- 2026-12-10 需求方确认 XF1305 / XI1305 / XS1305 均已完成真机验收；
  XF1305 的详细记录待补入 `docs/HARDWARE_TESTS.md`。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（99 source files）
pytest                        1089 passed（Git Bash 环境）
```

## v1.91 — 2026-12-10

主题：把 `PreflightService` 拆成本地校验、设备快照读取和计划装配。

### 变更

- 新增 `upgrades/local_validation.py`：`LocalPackageValidator` 与
  `LocalResourceReport`。本地包目录、候选唯一性、固件/Studio 内容校验从
  Application 下沉到 upgrades；`PreflightService.validate_local_resources`
  只做参数转接。
- 新增 `application/device_snapshot_reader.py`：连接、架构、身份、CO0 版本
  窗口、六类版本读取与预检门禁，返回不可变的 `DeviceSnapshot`。
- 新增 `application/plan_assembler.py`：只依赖 `DeviceSnapshot + AppConfig`
  生成 `UpgradePlan`，按固定顺序判定 SKIP/READY；`PackageResolver` 可注入。
- `PreflightService` 保留为兼容 facade，两个公开方法的签名不变；
  `LocalResourceReport` 继续从 `preflight_service` 导出，脚本和现有测试
  无需修改。
- 新增 `tests/unit/test_plan_assembler.py`（5 例）：固定顺序/READY、全部跳过、
  snapshot warnings、Servo 部分轴、跨 major。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（99 source files）
pytest                        1091 passed（Git Bash 环境）
```

## v1.90 — 2026-12-10

主题：把预检/复检的 CO0 版本读取窗口收敛为共享模块。

### 变更

- 新增 `application/co0_version_window.py` 的 `Co0VersionWindow`：统一管理
  CO0 置高、预检 reopen、轮询重试/超时和必定恢复。读取函数由调用方传入：
  预检使用 `session.read_versions`，复检保留 Studio 的严格读取模式。
- `PreflightService` 删除自己的 CO0 重试循环，改用共享窗口；行为保持不变：
  身份读取前 `set_high`、身份读取后 `reopen`、退出时恢复。
- `VerificationService` 删除自己的重试循环，改用共享窗口；首次读取失败后
  才置高，恢复失败仍向上抛出。
- `CO0_VERSION_TIMEOUT_S` / `CO0_VERSION_POLL_S` 成为单一来源，删除
  `CO0_PREFLIGHT_*` / `CO0_VERIFY_*` 两组重复常量。
- 新增 `tests/unit/test_co0_version_window.py`（8 例）：置高/恢复、重试、
  超时、`set_high`/`reopen`/`restore` 失败、非 `UpgradeError` 传播。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（96 source files）
pytest                        1086 passed（Git Bash 环境）
```

## v1.89 — 2026-12-10

主题：新增临时恢复脚本，用操作员给定的当前版本绕过 `get_servo_version` / `get_tgpio_version`。

### 变更

- 新增 `scripts/recover_with_assumed_versions.py`：通过包装会话，在
  `read_versions()` / `read_strict_versions()` 返回操作员给定的当前版本，
  不调用 SDK 版本接口；其余身份、架构、机型、包 SHA 和同 major 校验仍执行。
- Servo 仍保留 `ControllerFlashTool` 的断使能门禁；只有显式
  `--assume-motors-disabled` 且控制器 `state=4` 时，才把不可读的使能状态
  当作全部断使能；其它状态仍委托原会话，读取失败即阻断。
- 复检使用同一组假设版本，因此会如实显示“5.0.18 vs 5.0.19”这类不一致；
  脚本以模块是否 `INSTALLED` 判断烧写阶段完成，不把假设版本当作真实复检。
- 支持 `--dry-run`：只按假设版本构建计划，不上传、不烧写、不重启。
- 新增 `tests/unit/test_recover_with_assumed_versions.py`（5 例），验证
  Servo/End IO 假设版本、state=4 才允许断使能假设、其它状态仍阻断、
  `__getattr__` 委托。

### 验证

```text
ruff check / format --check   通过
pytest tests/unit/test_recover_with_assumed_versions.py   5 passed
```

## v1.88 — 2026-12-10

主题：给 End IO / Servo 恢复脚本增加预检 CO0 辅助参数，用于设备未使能时尝试读取版本。

### 变更

- `scripts/hardware_end_io_upgrade.py` 与 `scripts/hardware_servo_full_upgrade.py`
  新增 `--allow-preflight-co0`：只把 `common.preflight_co0` 置为 true，复用
  已有预检 CO0 辅助（置高 CO0 读版本、随后恢复，不使能电机、不运动）。
- 该参数不绕过设备身份、架构、版本同 major、包校验或 Servo 断使能门禁；
  版本读不到或无包时仍会阻断。
- 新增两个脚本测试，验证参数会写入配置且在预览路径生效。

### 验证

```text
ruff check / format --check   通过
pytest tests/unit/test_hardware_end_io_upgrade.py \
       tests/unit/test_hardware_servo_full_upgrade.py   48 passed
```

## v1.87 — 2026-12-09

主题：对齐 CLI 模块行的版本列，避免 `2.8.2`、`5.0.19` 等不同长度版本把箭头和附加信息拉斜。

### 变更

- `cli.py::_module_line` 为模块名、状态和两侧版本设置固定列宽；当前版本与
  目标版本分别补齐到 7 列，使 `->` 和 `installed`/`verified`/`[ERROR]`
  从同一列开始。
- 无附加信息的行会去掉尾部补齐空格，避免输出行尾空白。
- 更新 CLI 集成测试，按固定宽度验证 `5.0.19` 与 `5.0.18` 的箭头位置。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（95 source files）
pytest                        1071 passed
```

## v1.86 — 2026-12-09

主题：预检失败时仍显示配置中的模块清单，避免 CLI 只剩一条 BLOCKED 原因。

### 变更

- `application/result_service.py::ResultService.unplanned_modules()`：在
  尚未生成 `UpgradePlan` 时，按配置的 `common.items` 构造 `PENDING`
  模块结果，并带上配置目标版本。
- `device_for_error()` 增加 `modules` 参数，预检失败、连接失败、取消和
  工厂打开失败现在都会携带模块占位结果。
- `UpgradeOrchestrator` 在预检异常分支使用上述占位结果；模块状态统一为
  `PENDING`，不伪造 `SKIPPED`/`FAILED` 等未实际获得的状态。
- CLI 模块行对 `PENDING` 显示 `not executed`；若确实没有模块信息，显示
  `modules: not available (no plan was built)`。
- 更新编排器测试，断言预检失败/连接失败时仍返回 6 个配置模块。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（95 source files）
pytest                        1071 passed
```

## v1.85 — 2026-12-09

主题：优化 CLI 批次结果输出，按设备、模块、原因分层展示。

### 变更

- `cli.py::_print_result` 增加分隔线和批次总耗时，设备和模块结果改为对齐
  的多行表格：
  - 设备行：IP、最终状态、设备耗时；
  - 模块行：名称、状态、当前版本 → 目标版本、复检版本或错误码；
  - 失败原因单独换行并按 88 列折行，不再塞进设备行。
- 模块状态 `INSTALLED` 会显示 `installed`；复检成功显示
  `verified <version>`；失败显示 `[ERROR_CODE]`。
- 保持原有可解析子串：`Batch result: N/M device(s) successful` 和
  `<ip>: <STATE>`。
- 新增 CLI 集成测试，验证失败结果的分层输出和原因折行。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（95 source files）
pytest                        1071 passed
```

## v1.84 — 2026-12-09

主题：在测试配置中临时放行 XF1305。

### 变更

- `configs/.lower_versions.ini` 的 `allow_arm_models` 增加 `XF1305`
  （现为 `XI1305, XF1305`）。
- 不需要改代码：`ArmModel.XF1305` 已在 `RECOGNIZED_ARM_MODELS` 中，身份
  读取、SN 轴数映射（F=5）和 `allow_arm_models` 门禁均已支持；本次只使用
  显式测试例外，不改变正式支持组合 `XS1305 + DG1000`。
- 参数化 `test_build_plan_allows_explicit_extra_arm_model`，同时覆盖
  `XI1305`（6 轴）和 `XF1305`（5 轴）。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（95 source files）
pytest                        1070 passed
```

## v1.83 — 2026-12-09

主题：消除同一模块失败在日志中被四层重复打印为 ERROR 的噪音。

### 变更

- `upgrades/drivers/flash_tool.py`：断使能门禁拒绝从 ERROR 降为 DEBUG。
  具体原因由模块汇总和设备最终结果统一输出。
- `application/device_upgrade_runner.py`：模块失败汇总从 ERROR 降为
  WARNING，并去掉重复的 `reason`，只保留模块序号、错误码、target 和耗时。
- `application/upgrade_orchestrator.py`：删除 `run.failure` 分支的
  `module execution failed` ERROR；该异常已由模块汇总和最终设备结果记录。
  保留 `except UpgradeError` 的兜底日志，用于真正未预期的异常。
- `application/batch_manager.py`：设备最终结果仍是唯一 ERROR，并在消息前
  带上失败模块名（如 `servo: ...`），弥补模块上下文。
- 新增回归测试，断言设备失败只产生一条 ERROR，且包含模块名和错误码。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（95 source files）
pytest                        1069 passed
```

## v1.82 — 2026-12-09

主题：删除确认无实际调用的私有逻辑、空包和重复制品。

### 变更

- 删除空包 `src/xarm_upgrader/infrastructure/process/`：只有占位 docstring，
  全仓库无引用。
- 删除 `ParamikoSshTransport` 的私有死代码：
  - 未读取的 `_host` 属性（仅赋值，无任何读取方）；
  - 未调用的 `_read_available()` 静态方法。
- 删除未使用的 `RUN_FILE_NAME` 常量；安装脚本正文已直接使用
  `xArmX3-controler`，该常量没有调用方。
- 删除未调用的 `StudioPackageInfo.missing_keys()`；包校验在
  `read_package_info()` 内完成。
- 删除未调用的 `UpgradeItemType.display_name` 及 `_DISPLAY_NAMES` 表。
- 删除 `InstallReport.version_after` 字段：全仓库从未赋值或读取；
  安装前版本仍由 `version_before` 记录，安装后版本由重启复检读取。
- 删除重复制品：
  - `driver_update_tool/arm_tool.tar.gz`，与 `tools/arm_tool.tar.gz` 同
    SHA256 `4ff286cf...`；配置和文档只引用 `tools/`；
  - `packages/firmware/xarmstudio-aarch64-2.8.0.tar.gz`，与
    `packages/studio/` 下同名文件同 SHA256 `50a139ed...`；Studio 包目录
    由配置指向 `packages/studio`。
- 保留仅被测试/脚本使用或承载已核实安全语义的公共 API、状态机策略、
  安全解包辅助和 CRC 协议辅助；本次不改变 CLI/API 契约。

### 验证

```text
ruff check / format --check   通过
mypy src                      通过（95 source files）
pytest                        1068 passed
```

## v1.81 — 2026-12-09

主题：更正 Studio 版本来源文档，并以 `xarm-studio-server` 源码确认 WS `get_studio_info` 的取值逻辑。

### 变更

- 核对 `xarm-studio-server/command/info_cmd.py:99-120`：
  - `data.version` 来自 `common/version.py::__version__`，打包进 `xarmcore` 二进制，不是配置文件字段；
  - `release_config.json` 只提供 `xArmCoreVersion`、`xArmJediVersion`、
    `xArmDaemonVersion`、`xArmPythonSDKVersion` 等组件版本；
  - 该文件缺失或损坏时回退到 `default_release_config`，不影响 `data.version`。
- 更正 `docs/MODULES.md` Studio 小节、事项状态 #4，以及
  `docs/REUSE_MAP.md` 的 Studio 版本读取说明：SSH 读
  `xarm_config.json['version']` 的旧路径已废弃。
- `docs/TASKS.md` 的 2026-12-03 历史条目补充后续修正说明。
- 2026-12-09 实机只读核对 `192.168.1.76`：`xarm_config.json` 无顶层
  `version`、`xArmStudio.version=''`；`release_config.json` JSON 损坏且为
  `2.0.2`；WS 返回 `2.8.2`。

### 验证

```text
文档变更；未改代码，未运行 pytest。
```

## v1.80 — 2026-12-08

主题：把控制器适配层从具体型号名 `dg1000` 改为更通用的 `xarm_controller`。

### 变更

- 目录 `src/xarm_upgrader/devices/dg1000/` 重命名为
  `src/xarm_upgrader/devices/xarm_controller/`。
- 类名与函数名同步调整，行为不变：
  - `Dg1000DeviceSession` → `XArmControllerSession`
  - `Dg1000DeviceFactory` → `XArmControllerFactory`
  - `Dg1000VersionReader` → `XArmControllerVersionReader`
  - `Dg1000VerificationOutput` → `Co0VerificationOutput`
  - `read_dg1000_identity` → `read_lite6_identity`
- 同步更新源码、脚本、测试、架构图和任务文档中的 import、类名和路径。
- `ControllerModel.DG1000`、正式支持组合 `XS1305 + DG1000` 以及
  `docs/HARDWARE_TESTS.md` 中的 DG1000 实机记录保持原样；这次只改
  适配层命名，不改硬件事实或支持范围。

### 验证

```text
ruff check . / format --check   通过
mypy src                        通过（96 source files）
pytest                          1068 passed
```

## v1.79 — 2026-12-07

主题：新增受控的生产预检 CO0 能力，默认关闭。

### 变更

- `CommonConfig` 新增 `preflight_co0: bool = False`；配置
  `common.preflight_co0` 只接受 true/false（或 1/0），非法值报
  `ConfigurationError`。
- `PreflightService.build_plan()` 在开启时执行：
  读架构 → 置高 CO0 → 读身份并校验 SN/机型/控制器/架构 → CO0 拉低再
  拉高 → 轮询版本（30s 上限）→ 恢复 CO0 → 解析唯一包。
  恢复失败或任一校验失败不进入模块写阶段；计划 `warnings` 记录该例外。
  默认关闭时保持原只读行为。
- `VerificationOutputControl` 新增 `reopen()`；`Dg1000VerificationOutput`
  实现低→高切换并以回读确认，不改变 `restore()` 保存的原值。
- CLI 新增 `--allow-preflight-co0`；`--check` 会显示该开关状态。
- 新增 `scripts/hardware_preflight_co0.py`、`configs/.h44_preflight_co0.ini`
  与 3 例脚本测试；补充配置、预检、CLI、`reopen` 单元测试。
- `AGENTS.md` 第 2 条的执行说明：本能力是对“身份/版本/包校验前不得写
  设备”的显式、受控例外，仅允许可逆 CO0 数字输出；默认关闭，不得设为
  默认，也不得在未告知操作员时开启。

### 真机结果（H44）

- 控制器 `error_code=2`、未使能；生产 `build_plan()` 开启
  `preflight_co0=true` 后成功读取 servo/end_io；
- 计划：firmware/servo/end_io/safe/pwr `SKIPPED`，studio
  `2.8.2 → 2.8.0` `READY`，`requires_reboot=True`；
- CO0 恢复 0、GPIO 模块状态 0；未获取锁、未上传、未安装、未烧写、
  未重启、未使能、未运动；探针退出码 0；
- 原始输出：`log/h44_preflight_co0_script_20261207.out`。

### 真机结果（H45 完整生产路径）

- 生产 CLI 使用 `configs/.h44_preflight_co0.ini` 完成 Studio
  `2.8.2 → 2.8.0`：预检 CO0 读取 servo/end_io、唯一 `READY`、单次
  重启（128.6s）、复检 `VERIFIED`，批次 `SUCCESS`，195.6s，退出码 0；
- 随后用 `configs/.h11_restore_config.ini` + `--allow-preflight-co0`
  恢复 Studio `2.8.0 → 2.8.2`：同样由生产预检 CO0 读取版本、单次
  重启（66.8s）、复检 `VERIFIED`，批次 `SUCCESS`，143.5s，退出码 0；
- 最终只读检查：Studio `2.8.2`、CO0=0、GPIO 0/0、电机 6 轴断使能、
  `state=4`、`error_code=0`；未清错、未额外重启、未使能、未运动；
- 原始输出：`log/h11_prod_co0_upgrade_20261207.out`、
  `log/h11_prod_co0_restore_20261207.out`。

## v1.78 — 2026-12-07

主题：用生产 `run_upgrade()` 端到端验证重启后六类复检（H11）。

### 变更

- `api.run_upgrade()` 新增可选 `factory: DeviceFactory | None = None`，
  默认仍使用 `Dg1000DeviceFactory`；CLI 与默认行为不变。该参数仅用于
  测试台注入会话包装，不跳过任何身份、版本、包或写操作门禁。
- 新增 `scripts/hardware_post_reboot_verify.py`：
  - 生产预检 + 生产 `run_upgrade()` + 唯一一次重启 + 六类复检；
  - 测试台在身份读取后切换 CO0，并在窗口内重试版本读取；
  - 校验计划恰好一个 READY、批次 `SUCCESS`、六类状态/版本、boot_id
    变化、CO0 恢复原值和电机断使能；
  - 实际执行需 `--allow-write`、`--ack-co0-preflight` 与
    `--confirm-version`，支持 `--preview-only`。
- 新增 `configs/.h11_config.ini`：六项全部启用，Studio `2.8.2 → 2.8.0`
  为唯一 READY，其余目标等于当前版本。
- 新增 `tests/unit/test_hardware_post_reboot_verify.py`（13 例）；补充
  `test_api.py` 的 factory 转发测试，并更新 CLI 测试替身签名。

### 真机结果

- 计划：firmware/servo/end_io/safe/pwr `SKIPPED`，studio `READY`；
  `requires_reboot=True`。
- Studio 安装 58.6s；只重启一次，等待 132.3s；boot_id
  `ffd3f86f-...` → `6004b259-...`。
- 重启后首次读版本因 servo code 10 失败；生产 `VerificationService`
  自动置高 CO0 并重试成功。
- 复检：studio `VERIFIED 2.8.0`；firmware `2.8.2`、servo `5.0.19`、
  end_io `3.1.7`、safe `5.6.15`、pwr `5.6.11` 均 `SKIPPED` 且未变化。
- CO0 恢复 0、电机 6 轴断使能、清理完成；批次 `SUCCESS`，退出码 0，
  总耗时 201.1s。
- 原始输出：`log/h11_actual_20261207.out`；日志：`log/upgrade.log`。

### 已知边界

- 生产预检默认不置高 CO0。当前控制器 `error_code=2`，升级前
  servo/end_io 不可读；H11 测试台通过注入 factory 完成预检，未注入时
  预检仍会阻断。若要求生产预检完全自动，应另立受控的预检 CO0 任务。
- 当前设备 Studio 已为 `2.8.0`；恢复基线需另一次 `2.8.2` 升级。

### Studio 基线恢复（同日）

- `configs/.h11_restore_config.ini`：`studio 2.8.0 → 2.8.2` 为唯一
  `READY`；生产 `run_upgrade()` 安装 Studio、重启一次（等待 65.9s，
  `boot_id` 变化），重启后自动 CO0 复检通过：studio `VERIFIED 2.8.2`，
  其余五项未变化；批次 `SUCCESS`，耗时 135.0s。
- 测试台后置检查把重启前旧 SDK 的缓存 CO0=1 当成实际值，导致脚本退出
  码 1；生产复检已恢复 CO0=0，事后只读确认当前 `CO0=0`、电机断使能。
- 修复 `XArmCo0Controller._require_api()`：SDK 断连时抛
  `DeviceReadError`，后置检查改用新连接；新增断连 SDK 单元测试。
- 当前设备 Studio 已恢复 `2.8.2`；`error_code=2` 仍未清除。

## v1.77 — 2026-12-07

主题：把 CO0 置高接入生产重启后复检，无需使能电机即可读 servo/end_io。

### 变更

- 新增 `src/xarm_upgrader/devices/dg1000/verification_output.py`：
  - `Dg1000VerificationOutput` 保存 CO0 原值、置高并轮询回读，结束后恢复；
  - 以 rich 上报回读为准，不信任 `set_cgpio_digital` 的返回码；
  - CO0 不是通用输出或 GPIO 模块异常时拒绝写入；
  - 不调用 `motion_enable`、`set_mode`、`set_state` 或任何运动接口。
- `domain/ports.py` 新增 `VerificationOutputControl` 协议。
- `Dg1000DeviceSession.verification_output` 暴露上述控制对象。
- `VerificationService`：
  - 首次读取失败且计划包含 servo/end_io 时，临时置高 CO0 并轮询重试
    只读版本，结束后恢复 CO0；
  - 新增 `clock`/`sleep`/`co0_timeout_s` 注入，便于测试。
- `UpgradeOrchestrator` 把会话的 CO0 控制传给复检服务。
- 新增 `tests/unit/test_verification_output.py`（6 例），补充
  `test_verification_service.py`（6 例 CO0 场景）与编排器转发测试。

### 真机结果

- CO0-only：置高 CO0 后 servo `5.0.19` ×6 可读（1.242s），
  end_io `3.1.7` 可读（0.002s）；电机始终断使能。
- 生产 `VerificationService` 真机：首次读取因 servo code 10 失败 →
  自动置高 CO0 → 重试成功，servo/end_io `VERIFIED`；结束后 CO0=0、
  电机断使能。
- 当前控制器仍有 `error_code=2`（急停 IO）；本次未自动清错、未自动重启。
- 完整 `run_upgrade()` 重启后的六类复检（H11）仍待执行。

## v1.76 — 2026-12-07

主题：H43 CO0 置高 + 使能复检探针（部分）。

### 变更

- 新增 `scripts/hardware_co0_enable_probe.py`：
  - 先只读预览架构、身份、控制器状态、CO0、电机状态和版本基线；
  - 实际模式可置高 CO0、使能、读版本，并在结束时强制断使能、恢复 CO0；
  - 新增 `--co0-only`：只置高 CO0 并等待版本可读，不调用 `motion_enable`；
  - CO0/使能/mode/state 以回读为准，不只看 SDK 返回码；
  - `error_code != 0` 时拒绝写入；恢复阶段不因“当前回读等于原值”而跳过。
- 新增 `tests/unit/test_hardware_co0_enable_probe.py`（19 例）。
- `docs/HARDWARE_TESTS.md §3.35`、`docs/TASKS.md` 记录 H43 进展。

### 真机结果

- 生产工具 `xarm_new_product_tool` 没有 CO0 置高逻辑；本项为新增流程。
- 只读预览通过：state=4、error_code=0、六轴断使能、CO0 function=0。
- 实际写 CO0：SDK 返回 code 1，但 rich 上报回读确认 CO0 已置高；
  说明返回码不可信且上报有延迟。
- `motion_enable(True)` 在 state=4 被判 `not ready to move`，电机未使能；
  控制器进入 `error_code=2`（急停 IO 触发），servo axis 1 code 40。
- 探针已恢复：电机断使能、CO0=0。未自动清错、未自动重启。
- `--co0-only` 真机复测：置高 CO0 后 6 轴 servo `5.0.19` 全部可读，
  确认**不需要使能电机**即可读取 servo 版本；end_io 仍返回 code 10，
  等待 20s 无变化。结束时 CO0 已恢复 0、电机断使能。
- 后续：评估把“置高 CO0 → 读 servo → 恢复”接入生产复检；end_io 需在
  ready/使能状态另行验证。

## v1.75 — 2026-12-07

主题：H30 包损坏本地预检；SHA256 防篡改按生产工具行为不实现。

### 变更

- 新增 `scripts/hardware_corrupt_package.py`：
  - 截断真实固件包，验证本地预检、CLI `--check` 与 `run_upgrade()`
    都在连接设备前失败；
  - 重新打包并修改控制器二进制，记录“结构合法、SHA 不同”的包会被
    接受，与生产工具一致；
  - 用 `SpyFactory` 记录并拒绝任何连接，真实设备零 I/O。
- 修复 `src/xarm_upgrader/api.py`：`run_upgrade()` 在创建批次、连接设备
  之前调用 `validate_local_resources()`，坏包不再等到连接后才发现。
- 修复包读取边界：`infrastructure/filesystem/archive.py`、驱动工具归档、
  固件包、Studio 包读取都捕获 `EOFError`，截断 gzip 统一转成
  `ResourceValidationError`，不再抛裸异常。
- 新增 `tests/unit/test_hardware_corrupt_package.py`（11 例），并补充
  `test_api.py`、`test_package_resolver.py`、`test_studio_package.py`
  回归。
- `docs/HARDWARE_TESTS.md §3.34` 记录结果，H30 标记 `[x]`。

### 结果

- 截断归档：`RESOURCE_INVALID`，CLI exit 2，`run_upgrade` 在
  `open_calls=0` 时阻断。
- 重新打包的合法改动包：本地预检通过、解析器接受，行为与生产工具一致；
  SHA256 由 `e4a8f4f4…` 变为 `d4e7a5a8…`，仅作记录。

### 说明

- 生产工具审计：`xarm_new_product_tool` 没有 SHA256/MD5 包防篡改校验；
  `common/transport/ssh.py:289` 只比上传后的文件大小，
  `handlers/tools/cmds/remote_cmd.py:383-401` 只检查 Studio 关键文件
  非空，大小相等检查已被注释。按用户 2026-12-07 指示，本工具保持
  一致：SHA256 只用于报告留痕。
- 现有校验能阻断截断/不可读归档，但不防篡改；发布包仍需受信渠道。
- 探针未连接设备、未获取锁、未上传、未安装、未烧写、未重启。

## v1.74 — 2026-12-07

主题：H29 控制器磁盘不足真机通过，上传失败不进入安装。

### 变更

- 新增 `scripts/hardware_disk_full.py`：
  - 用 `/dev/full` 触发真实内核 `ENOSPC`，不填满控制器真实分区；
  - 预检 `/dev/full` 可写、是字符设备，并用 `dd` 确认写入返回
    `No space left on device`；
  - 用真实固件包走真实 SFTP 上传，预期安装器返回 `TRANSFER_FAILED`；
  - 校验步骤只有 `check_package`，没有 `upload_script` / `run_install`；
  - 包装器只允许清理命令，`chmod` 与安装脚本即使被意外调用也会被阻断；
  - 测试前后复核安装日志未变化、测试脚本不存在、设备锁已释放。
- 新增 `tests/unit/test_hardware_disk_full.py`（15 例）。
- `docs/HARDWARE_TESTS.md §3.33` 记录结果，H29 标记 `[x]`。

### 真机结果（XI1305 + DG1000）

- `/dev/full` 预检：字符设备、可写、`dd` 返回 ENOSPC；
- 19,476,480 bytes 固件包上传失败，`error_code=TRANSFER_FAILED`；
- 安装步骤只有 `check_package`，无 `chmod`/安装脚本/烧写/重启；
- 安装日志 stat 前后一致；测试脚本不存在；设备锁已释放。

### 说明

- paramiko 对 SFTP 写失败只报告笼统的 `Failure`，因此额外用 `dd` 预检
  证明 `/dev/full` 确实返回 ENOSPC。
- 本次覆盖上传阶段磁盘不足；解压阶段失败会走 `run_install` 非零分支，
  由 H31 覆盖。
- 本次未修改生产代码；唯一真实写入是设备锁，已释放。

## v1.73 — 2026-12-07

主题：H28 重启等待中网络中断真机通过，修复重启路径对
`RemoteCommandError` 的处理。

### 变更

- 新增 `scripts/hardware_reboot_wait_interrupt.py`：
  - 重启前校验 aarch64、身份与全部轴断使能；
  - 只下发一次真实 `sudo reboot`；
  - 等待阶段注入客户端网络中断（0.5s 后 `wait_until_ready()` 抛
    `ConnectionError`）；
  - 独立等待设备恢复，并以 journal 新增启动数必须为 1 判定未重复重启。
- 修复 `src/xarm_upgrader/devices/dg1000/session.py`：
  - `reboot()` 与 boot_id 读取把 `RemoteCommandError` 视为预期断连；
  - `wait_until_ready()` 的 SSH 探测与 connect 阶段捕获
    `RemoteCommandError`，端口刚开但服务未稳定时返回“未就绪”而不是抛出。
- 修复 `src/xarm_upgrader/application/reboot_service.py`：
  - `_REBOOT_DROP_EXCEPTIONS` 加入 `RemoteCommandError`；
  - 等待失败原因保留异常文本，便于区分网络中断与超时。
- 新增 `tests/unit/test_hardware_reboot_wait_interrupt.py`（19 例），
  并补充 `test_device_session.py`、`test_reboot_service.py` 回归。
- `docs/HARDWARE_TESTS.md §3.32` 记录结果，H28 标记 `[x]`。

### 真机结果（XI1305 + DG1000）

- 一次 `sudo reboot`；等待阶段 `ready=false`，`waited_s=0.834`；
- 未重发重启；SSH 端口 3.0s 后关闭；
- 设备自行恢复，`boot_id` 改变，journal 只增加 1 次启动；
- 全程不升级、不上传、不烧写、不使能。

### 说明

- H27 的传输层加固使断连稳定抛 `RemoteCommandError`，本次 H28 发现
  重启路径未捕获它，会把正常重启误判为失败；已修复。
- 实机确认关机时 rsyslog 可能来不及写入 `sudo reboot` 的 `auth.log`
  记录；重启次数以 journal 启动列表为准。
- 网络中断为客户端注入，不是物理断网；未覆盖“等待预算耗尽”分支（H36）。

## v1.72 — 2026-12-07

主题：H27 执行命令中网络中断真机通过，传输层异常归一化。

### 变更

- 新增 `scripts/hardware_command_interrupt.py`：
  - `timeout` 用例：`sleep 30` + 1s 超时；
  - `drop` 用例：`sleep 30` + 0.5s 后关闭底层 SSH；
  - 两个用例都必须抛 `RemoteCommandError`（`REMOTE_COMMAND_FAILED`）；
  - 结束后用新会话确认设备仍可连接。
- 真机结果（XI1305 + DG1000）：
  - timeout：1.041s，`remote command timed out after 1s while reading
    output`；
  - drop：0.504s，`remote command did not return an exit status; the
    connection may have been closed`；
  - 设备随后重连成功；全程只执行 `sleep`，无写操作。
- 修复 `src/xarm_upgrader/infrastructure/ssh/paramiko_transport.py`：
  - `recv` 抛 `TimeoutError` 时输出明确超时信息（paramiko 的
    `socket.timeout` 文本通常为空）；
  - `recv` / stderr / exit-status 阶段的 `SSHException`、`OSError`、
    `EOFError` 统一转 `RemoteCommandError`；
  - `recv_exit_status() < 0` 时抛 `RemoteCommandError`，不再把 `-1`
    当普通退出码。
- 新增 `tests/unit/test_hardware_command_interrupt.py`（8 例）与
  `test_ssh_transport.py` 4 例传输层回归。
- `docs/HARDWARE_TESTS.md §3.31` 记录结果，H27 标记 `[x]`。

### 说明

- 第一次真机运行中，drop 用例返回 `exit_status=-1` 的“普通结果”，
  被探针判为 unexpected success；修复后复测通过。
- 断连由客户端定时器关闭真实 SSH 连接模拟，不是物理断网。
- 远程 `sleep 30` 可能短暂残留，随后自行退出。

## v1.71 — 2026-12-07

主题：L3 故障注入开始，H26 上传中网络中断真机通过。

### 变更

- 新增 `scripts/hardware_upload_interrupt.py`：
  - 正常会话读取身份、获取设备锁，并确认测试专用远端路径不存在；
  - 故障会话用 `InterruptingTransport` 包装真实 `ParamikoSshTransport`；
  - `sftp.put` 进度到 25% 时抛错并关闭底层连接，模拟上传中断；
  - 注入后阻断所有远端命令，安装脚本不可能执行；
  - 测试使用 `tmp-h26-upload-interrupt` 与 `install_firmware_h26.sh`，
    不覆盖生产临时文件。
- 真机结果（XI1305 + DG1000）：
  - 19,476,480 bytes 上传到 4,882,432 bytes 时中断；
  - 安装报告 `failure_step=transfer`、`error_code=TRANSFER_FAILED`；
  - 步骤只有 `check_package`，无 `upload_script`/`run_install`；
  - 安装日志 stat 前后一致；无 reboot 命令；
  - 测试残包已删除；锁已获取并释放。
- 新增 `tests/unit/test_hardware_upload_interrupt.py`（15 例）。
- `docs/HARDWARE_TESTS.md §3.30` 记录结果，H26 标记 `[x]`。

### 说明

- 中断由客户端在 SFTP 进度回调处主动触发并关闭连接，不是物理断网；
  应用侧看到的是同一种 `TransferError`。
- 本测试直接调用生产 `FirmwareInstaller`，不经过完整批次编排；编排层
  失败停机与不重启已由 H13/H14/H16 覆盖。
- 测试确实写入了一个 4.88 MB 的部分临时包，随后删除；未安装、未使能、
  未重启。

## v1.70 — 2026-12-07

主题：H25 板号 8/12 范围拒绝真机通过。

### 变更

- 新增 `scripts/hardware_board_scope_probe.py`：
  - 只读连接并读取架构/身份；
  - 用 `NoIoSession` 代理阻断 `execute_command`、`upload_file` 与
    `read_motor_enable_states`，确保拒绝路径不会触达设备；
  - 对 `[8]`、`[12]`、`[1, 8]` 调用生产 `ControllerFlashTool.flash()`。
- 真机结果（XI1305 + DG1000）：
  - 三个用例均在 `check_boards` 返回 `FLASH_PROTOCOL_FAILED`；
  - `boards_executed=0`，远端命令/上传/电机读取均为 0；
  - 混合 `[1, 8]` 直接拒绝，未先烧写合法板 1。
- 新增 `tests/unit/test_hardware_board_scope_probe.py`（5 例）。
- `docs/HARDWARE_TESTS.md §3.29` 记录结果，H25 标记 `[x]`。

### 说明

- 本探针只验证范围拒绝，不验证板 8/12 的实际烧写（本就不在生产范围）。
- 未写设备、未获取锁、未重启。

## v1.69 — 2026-12-07

主题：H24 `flash_retry=0` 真机证据（控制器 `auth.log` 回查）。

### 变更

- 读取控制器 `/var/log/auth.log.1`，按本工具的 sudo 包装形式
  `/bin/sh -c python3 .../flash.py` 统计 2026-12-04 H18 两次真实失败窗口：
  - 16:22:35 第一次失败：仅 1 条 `flash.py 7 1 0 600`；
  - 17:27:42 第二次失败：仅 1 条 `flash.py 7 2 0 600`；
  - 两次失败后均无第二次调用，符合“失败板只调用一次”。
- 对比 16:55:07–16:56:16 同板 5 次调用：命令形式为
  `COMMAND=/usr/bin/python3 ...`，不是本工具的 `/bin/sh -c` 包装；其
  3 软 + 2 硬序列与生产工具重试一致，来自另一个客户端，不是本工具。
- 代码审计：`_parse_flash_retry` 与 `UpgradeContext` 强制 `flash_retry=0`；
  `ControllerFlashTool` 每板只调用一次，失败立即 `break`；单测
  `test_flash_never_retries` 已锁定。
- 新增证据文件 `log/h24_authlog_20261207.txt`（不入库）。
- `docs/HARDWARE_TESTS.md §3.28` 记录结果，H24 标记 `[x]`。

### 说明

- 本次没有触发新的烧写失败，也没有额外写设备；证据来自控制器已有的
  sudo 日志。
- 2026-12-04 失败时尚未增加逐板输出日志；命令计数与 19.1s/19.15s 的单次
  失败时长一致。

## v1.68 — 2026-12-07

主题：H21 真实 `flash.py` 输出解析真机通过。

### 变更

- 新增 `evaluate_flash_output()` 与 `FlashOutputVerdict`，把“退出码 + 
  `ALL_SUCCEED_FLAG` + `SINGLE_SUCCEED_FLAG`”判定从 `_flash_one()` 抽成
  可用真实输出回放的纯函数；`ControllerFlashTool` 行为不变。
- 新增 `scripts/hardware_flash_output_probe.py`：
  - 只读连接，校验架构与身份；
  - 确认远端 `flash.py` 已存在，不自动上传；
  - 执行真实 `flash_joint_firmware(<axis>, [])`：空 servo 列表路径在驱动
    切换前返回 False，不 kill、不 rmmod/insmod、不打开串口、不烧写、不重启；
  - `logging.basicConfig(level=logging.INFO)` 让 `finally` 的
    `ALL_SUCCEED_FLAG:F` 写入 stderr；
  - 需要 `--allow-output-probe` 才执行。
- 真机结果（XI1305 + DG1000）：`exit_status=0`、`flag=F`、
  `judged_succeeded=false`、`FLASH_PROTOCOL_FAILED`，满足“退出码 0 但标记 F
  仍判失败”。
- 真实成功输出回放：H18 axis 1 与 PWR recovery 的归档 `output_tail`
  （`ALL_SUCCEED_FLAG:T`、`SINGLE_SUCCEED_FLAG:T,1`）判定成功；样本固化在
  `tests/fixtures/flash_output/`。
- 新增 `tests/unit/test_flash_output_judgement.py`（6 例）与
  `tests/unit/test_hardware_flash_output_probe.py`（8 例）。
- `docs/HARDWARE_TESTS.md §3.27` 记录结果，H21 标记 `[x]`。

### 说明

- 本次 F 来自真实 `flash.py` 的空 servo 列表失败路径，不是 YModem 烧写
  失败；2026-12-04 两次真实 YModem 失败同样是退出码 0 + F 并被判 FAILED，
  但当时未保留逐板原始输出。
- `ALL_SUCCEED_FLAG:T` 仍只表示 YModem 完成，不证明版本正确。

## v1.67 — 2026-12-07

主题：H17 真实并发锁冲突真机通过。

### 变更

- 两个独立 OS 进程争抢同一把设备锁：
  - A（client_id=`h17-holder`）持锁 6s；
  - B（client_id=`h17-contender`）加锁得到 `DEVICE_BUSY`（FOREIGN）；
  - B 未删除/覆盖锁，锁内 client_id 仍为 A；
  - A 主动释放后锁为 `LOCK_ABSENT`。
- 同 client_id、PID 存活返回 HELD 的路径由 H6 lock smoke 覆盖。
- `docs/HARDWARE_TESTS.md §3.26` 记录结果，H17 标记 `[x]`。

## v1.66 — 2026-12-07

主题：H16 退出码与汇总真机通过。

### 变更

- 无需升级：`NO_UPGRADE_REQUIRED`，1/1 成功，退出码 0。
- 阻断：无 `allow_arm_models` 时 `BLOCKED [DEVICE_IDENTITY_INVALID]`，退出码 1。
- 失败：不可达 IP `FAILED [CONNECTION_FAILED]`，退出码 1。
- 配置错误：不存在的配置文件 `CONFIGURATION_INVALID`，退出码 2。
- 资源错误：缺失 `package_root` 的 `--check` 返回 `RESOURCE_INVALID`，退出码 2。
- 停止：沿用 H13 三轮取消的 `STOPPED`，退出码 1。
- CLI 汇总输出批次成功数、设备状态、逐模块状态、错误码与 warnings。
- `docs/HARDWARE_TESTS.md §3.25` 记录结果，H16 标记 `[x]`。

### 说明

- 本轮未执行新的写升级；成功升级的 0 由 `exit_code_for_batch` 单测与既有
  H7/H8/H18–H20 的生产 `run_upgrade` 成功记录覆盖。

## v1.65 — 2026-12-07

主题：H15 重跑语义真机通过。

### 变更

- 连续两次独立 CLI 重跑，每次都重新连接、重新识别身份、重新读取六类版本、
  重新生成计划；六项全部 `SKIPPED`，`NO_UPGRADE_REQUIRED`，各 1.2s，退出码 0。
- 两次均未获取设备锁、未写设备、未重启；`api.run_upgrade()` 不读取任何历史
  状态，每次新建 BatchManager 与会话。
- H13 部分状态重跑也证明按实时版本跳过（studio 2.8.2 skip、safe 5.6.14→
  5.6.15），没有沿用旧计划。
- `docs/HARDWARE_TESTS.md §3.24` 记录结果，H15 标记 `[x]`。

## v1.64 — 2026-12-07

主题：H14 单台机械臂下的失败隔离验证。

### 变更

- 新增 `configs/.h14_config.ini`（六项全等于当前版本）与
  `configs/.h14_ips.txt`（不可达 IP + 真实 IP）。
- 真机验证：第 1 台连接失败 8.4s 后 `FAILED [CONNECTION_FAILED]`，批次继续；
  第 2 台重新建会话、重读身份/版本，全部 `SKIPPED`、`NO_UPGRADE_REQUIRED`；
  批次 1/2 成功、退出码 1，真实机械臂未加锁/未写/未重启。
- `configure_logging()` 将 `paramiko` logger 设为 `CRITICAL`，避免连接失败时
  原始 traceback 污染控制台；工具自身的结构化错误保留。
- `docs/HARDWARE_TESTS.md §3.23` 记录结果；H14 记 `[~]`（两台真实机械臂
  的时间线待补）。

## v1.63 — 2026-12-07

主题：H13 Ctrl+C 四个安全边界真机通过。

### 变更

- 无功能代码变更；补充 `docs/HARDWARE_TESTS.md §3.22` 真机记录，H13 标记 `[x]`。
- 三轮手动真实 Ctrl+C 使用完整六项流程：
  - 预检期间取消 → `STOPPED (stage: lock)`，无锁、无写；
  - Studio 安装期间取消 → 当前模块完成后停止，不重启；
  - Safe 烧写期间取消 → 烧写仍完成，重启检查处 `STOPPED (stage: reboot)`，不重启。
- 复检通过：firmware 2.8.2 / studio 2.8.2 / servo 6×5.0.19 /
  end_io 3.1.7 / safe 5.6.15 / pwr 5.6.11。

### 风险与后续

- 首次尝试因根分区空间不足导致 Studio 解包失败；安装器已回滚，清理
  `/tmp/linux` 与 2025 年旧 Studio 轮转日志后重跑成功。
- Studio 安装后服务未自动重启；18330 探测落空时会误选旧固件密码并导致
  SSH 认证失败，需评估双密码尝试或更可靠的固件代际判断。
- `software-bak` 已通过生产 `StudioInstaller.cleanup_backup()` 清理（exit 0），
  清理后 strict smoke 仍通过；根分区可用约 1.1G。

## v1.62 — 2026-12-07

主题：控制台逐步进度日志。

### 变更

- 新增 `progress_logger(ip, module)`，统一携带 IP 与模块上下文；CLI 默认把
  INFO 同时输出到控制台（stderr）与 `<log_dir>/upgrade.log`。
- 批次层：批次开始/结束、每台设备 `i/N` 开始与最终状态、取消后不启动后续设备。
- 预检层：连接、架构、身份（SN/机型/控制器/轴数）、六类版本、选包。
- 计划层：每个模块 `当前 -> 目标` 或 `(skip)`、`requires_reboot`、计划警告。
- 写阶段：加锁、逐模块 `i/N` 安装/跳过/失败/取消、Studio 上传/备份/安装/
  校验/回滚、驱动板准备与逐板烧写耗时。
- 重启与复检：重启下发、重连等待、就绪耗时；逐模块 `verified` /
  `unchanged` / 失败原因；清理与批次汇总。
- 新增日志单测：上下文格式化、固定 IP/模块、模块进度关键行。
- `docs/DEVELOPMENT.md` 新增“进度日志”章节。

## v1.61 — 2026-12-07

主题：Safe/PWR 次版本一致性提示（平台提示，不阻断）。

### 变更

- `PreflightService.build_plan()` 在本次运行涉及 Safe/PWR 至少一项时，
  比较**升级后的生效版本**（`READY` 取配置目标，`SKIPPED` 或未启用取设备
  当前版本）的 `major.minor`；不一致时写入计划 `warnings`，**不阻断**写操作。
- 新增两例单元测试：次版本不一致产生警告；同一 `major.minor` 不产生警告。
- 文档记录平台提示：Safe 与 PWR 属于同一电源管理固件族，应尽量保持次版本
  相同，版本差距过大可能不兼容；H20 PWR 5.5.4 事故根因仍待平台最终确认。

## v1.60 — 2026-12-07

主题：XI1305 临时兼容（只放宽机型门禁）。

### 变更

- 新增可选配置 `[common] allow_arm_models`，默认空；只接受已识别的
  1305 机型（XF1305/XI1305/XS1305）。
- 新增 CLI `--allow-arm-model MODEL`（可重复），与配置中的值叠加；
  `scripts/hardware_smoke.py` 增加同名参数。
- `ensure_upgrade_supported()` 增加 `allowed_arm_models` 参数：只放宽
  机型门禁；SN 格式/代际、SN→轴数交叉校验、控制器 SN/型号、架构、六类
  版本、包唯一匹配与 SHA256、跨 major、设备锁全部保留。
- `PreflightService` 在计划 `warnings` 中记录临时例外。
- 测试配置 `configs/*.ini` 增加 `allow_arm_models = XI1305`（本地文件）。
- 新增单元/集成测试：配置解析、身份门禁、计划 warning、CLI 合并与非法值。

### 验证结果

- 实机以 XI1305 / 6 轴出现：SN `XI130504F56A13`、`axis=6`、
  `device_type=6`。
- `hardware_smoke --plan --allow-arm-model XI1305` 通过；计划 warning 正确。
- H18 预览：`servo READY 5.0.19 → 5.0.18`，`axes_to_flash=[1..6]`。
- 未执行任何锁、上传、烧写或重启；XI1305 仍未完成真机写路径验收，
  正式支持仍是 XS1305 + DG1000。

## v1.59 — 2026-12-07

主题：PWR 应急恢复烧写（项目负责人明确授权的低层路径）。

### 变更

- 新增 `scripts/hardware_pwr_recovery.py`：控制器 not ready、正常预检读不到
  版本时，直接调用生产 `ControllerFlashTool` 烧写 11 号板；仍校验身份、
  控制器型号、架构、PWR 包唯一匹配与 SHA256。必须同时提供
  `--allow-pwr-recovery-write` 与 `--ack-preflight-bypass`。
- `Dg1000DeviceSession` 新增只读 `read_end_io_version()`；恢复路径在
  `get_tgpio_version` 可读时传入真实末端版本，读不到时省略（11 号板不使用）。
- `docs/HARDWARE_TESTS.md` 新增 §3.21（恢复记录）与 §15（脚本说明）；
  H20 行同步；`docs/TASKS.md` 同步。

### 验证结果

- PWR `5.5.4 → 5.6.11` 恢复烧写：`ALL_SUCCEED_FLAG:T`、YMODEM 成功、
  board 11 `upgrade success`、重启等待 100.59s。
- 复检 `power_board=(0,[5,6,11,5,6,14])`：PWR 5.6.11、Safe 5.6.14。
- 操作员松开急停并使能后，`hardware_smoke --strict` 通过：firmware 2.8.2 /
  studio 2.8.0 / end_io 3.1.6 / safe 5.6.14 / pwr 5.6.11 / servo 7×5.0.19。

### 例外说明

本次跳过的是 `PreflightService` 的整包版本读取（控制器当前读不到
servo/safe/pwr 版本），由项目负责人明确授权；包唯一匹配与 SHA256 未跳过。

## v1.58 — 2026-12-04

主题：H20 Safe/PWR 真机结果；PWR 降级后控制器异常，按 H23 停止。

### 验证结果

- Safe（板号 10）`5.6.15 → 5.6.14`：模块 INSTALLED、批次 105.42s；自动复检
  因未使能 code 10，操作员使能后只读复检 `safe 5.6.14`，其它版本未变。
- PWR（板号 11）`5.6.11 → 5.5.4`：模块 INSTALLED、批次 94.17s；重启后
  控制器 `state=(0,5)`、`motor_enable_states` 全 -1、servo 版本 code 10、
  `power_board_version=[0,0,0,0,0,0]`。操作员使能无效，按 H23 硬重启后仍为
  state 5，版本仍不可读。
- PWR 升回 5.6.11 因预检无法完成版本校验而未执行任何写操作（AGENTS 规则 2）；
  按 H23 停止工具写操作，交平台/硬件恢复。

### 变更

- `configs/pwr_config.ini` 增加警告：禁止再次执行 5.5.4 目标，除非平台/
  硬件团队给出恢复方案。
- `docs/HARDWARE_TESTS.md` 新增 §3.19（Safe 通过）与 §3.20（PWR 异常）；
  H20 记 `[~]`。`docs/TASKS.md` 同步。

## v1.57 — 2026-12-04

主题：H20 Safe/PWR 独立烧写联调脚本。

### 变更

- 新增 `scripts/hardware_safe_pwr_upgrade.py`：`--item safe|pwr` 一次只启用
  一个模块，复用生产 `run_upgrade()`；实际烧写需要匹配模块的
  `--allow-safe-write` / `--allow-pwr-write`、`--confirm-version` 与
  `--ack-platform-recovery`。
- 新增配置文件，按模块命名而非 H 编号：`configs/safe_config.ini`（目标
  `5.6.14`）、`configs/pwr_config.ini`（目标 `5.5.4`）。
- 新增 29 例单元测试：计划契约、模块匹配授权、生产批次接线、失败语义与
  默认配置路径。
- 真机只读预览通过：safe `5.6.15 → 5.6.14`（board 10）、pwr
  `5.6.11 → 5.5.4`（board 11），零写操作。
- `docs/HARDWARE_TESTS.md §14`、`docs/TESTING.md`、`docs/TASKS.md` 同步。

## v1.56 — 2026-12-04

主题：断使能门禁限定为 Servo 模块。

### 变更

- `ControllerFlashTool` 只在包含 Servo 板（板号 1-7）时读取
  `motor_enable_states` 并拒绝使能状态；末端（9）、安全（10）、电源（11）
  板不在该门禁范围内，使能状态下也可烧写。
- 新增回归测试：末端/安全/电源烧写不读取使能状态、不会因使能而阻断；
  Servo 行为不变。
- `hardware_end_io_upgrade.py` 移除预览的 `motor-enable-states` 探针，
  更新说明：末端烧写不要求断使能，但预检仍需版本可读（不要按急停）。
- 文档同步：`MODULES.md`、`DRIVER_FLASH.md §8`、`TESTING.md`、
  `HARDWARE_TESTS.md §13/§3.17`、`TASKS.md`。

### 验证结果

- 2026-12-04 使能状态下完成 End IO `3.1.7 → 3.1.6`：模块 INSTALLED、批次
  50.29s、控制器重启；自动复检因机械臂未使能返回 code 10（不是烧写失败），
  操作员使能后只读复检 `end_io 3.1.6`，其它模块版本未变。
- 新版末端板 Boot ID 9 路径通过；V1.x → Boot ID 1 待 V1.x 板（H40），
  H19 记 `[~]`。

## v1.55 — 2026-12-04

主题：H19 End IO（板号 9）烧写联调脚本与只读预览。

### 变更

- 新增 `scripts/hardware_end_io_upgrade.py`：复用生产 `run_upgrade()`，只
  启用 `end_io`，由生产 `EndIOUpgrader` 烧写 9 号板；预览显示 `board_id`、
  `boot_id`（1.x → 1，2.x/3.x → 9，其它 major 阻断）与使能状态。
- 新增 `configs/.h19_config.ini`：只启用 end_io，目标 `3.1.6`（当前
  `3.1.7`，同 major 降级）。
- 新增 24 例单元测试：计划契约、Boot ID 展示、授权前置、生产批次接线与
  失败语义。
- 真机只读预览通过：`end_io READY 3.1.7 → 3.1.6`、唯一包（SHA256
  `7b1708f2…`，52,348 bytes）、`boot_id=9`；`enabled_axes=[1..7]`，实际
  烧写待操作员断使能后执行。
- `docs/HARDWARE_TESTS.md §13`、`docs/TESTING.md`、`docs/TASKS.md` 同步。

## v1.54 — 2026-12-04

主题：测试脚本的 INI 配置集中到仓库根目录 `configs/`。

### 变更

- 新增 `configs/`，移入 `.h7_config.ini`、`.h8_config.ini`、
  `.h8_rollback_config.ini`、`.h12_config.ini`、`.h18_config.ini`、
  `.h18_upgrade_config.ini`。
- H7、H8、H8 回滚、H12、H18 单轴/全轴脚本的 `--config` 默认值与用法示例改为
  `configs/...`；`docs/TESTING.md`、`docs/HARDWARE_TESTS.md` 同步。
- 配置内的 `ips.txt`、`packages`、`tools`、`log` 仍相对项目根目录解析；从仓库
  根目录运行脚本的行为不变。
- 单元测试同步断言新的默认配置路径。

## v1.53 — 2026-12-04

主题：H18 Servo 全轴 7 轴真机烧写通过；断使能状态约束与复检报告修复。

### 验证结果

- 目标 `5.0.19`（测试前基线），可读断使能状态（Studio 断使能、state 0）：
  生产 `run_upgrade()` 完成 7 轴 `5.0.18 → 5.0.19`，控制器重启；批次耗时
  192.07s。重启后自动复检因机械臂尚未使能返回 code 10
  （`DEVICE_READ_FAILED`），不是烧写失败；操作员在 Studio 使能后只读复检
  7 轴全部 `5.0.19`。
- 反例：机械臂使能时以目标 5.0.19 执行实际全轴命令，1.5s 内返回
  `DEVICE_NOT_DISABLED`，未上传、未烧写、未重启。

### 修复

- 编排层复检抛异常时保留已执行的模块结果（此前报告为 `modules=[]`，
  无法判断烧写是否完成）。
- SDK 适配器对 `get_servo_version` code 10 增加提示：急停/未使能状态下
  版本不可读；应在控制器/Studio 中断使能（state 0），不要按急停。
- 文档与脚本说明更新：生产工具的“按急停再松开”会在本工具的预检阶段
  导致 code 10；本工具需要可读的断使能状态。
- 新增回归测试：复检异常保留模块结果、code 10 提示、门禁提示文案。

### 未完成

- 自动复检的重启等待/使能窗口仍需优化（H11）：当前需操作员在重启窗口内
  及时使能，否则批次判 FAILED 但烧写已完成。

## v1.52 — 2026-12-04

主题：Servo 烧写前置断使能校验；移除同版本跳过。

### 背景

H18 全轴两次运行都在第一个选中的轴返回 `ALL_SUCCEED_FLAG:F`（约 19s）。
第一次误判为 axis 1 已是 `5.0.18` 又被重烧；第二次已跳过 axis 1，axis 2
的 `5.0.19 → 5.0.18` 正常降级仍然失败，排除该假设。项目负责人确认根因是
**机械臂仍处于使能状态**；生产工具明确要求烧写前断使能（按急停再松开）。

### 变更

- 移除 `ServoUpgrader.board_ids()` 的同版本轴跳过：模块 `READY` 时按
  `1..axis_count` 烧写全部轴；全部轴达标时由预检判 `SKIPPED`，不进入安装。
- `ControllerFlashTool.flash()` 在上传任何文件前读取 SDK rich 上报的
  `motor_enable_states`；任一轴使能、为 `-1`（上报未到）或读取失败都拒绝
  烧写（`DEVICE_NOT_DISABLED` / `DEVICE_READ_FAILED`），不上传、不切换驱动。
- `DeviceSession`、SDK 适配器与 `Dg1000DeviceSession` 增加只读方法
  `read_motor_enable_states()`（0=断使能，1=使能）。
- 单轴/全轴 H18 脚本预览增加 `motor-enable-states` 只读探针，授权前显示
  哪些轴仍使能；全轴脚本不再计算 `axes_already_at_target`。
- 新增回归测试：使能时阻断（不上传）、状态未知/覆盖不足阻断、SDK 适配器
  `0/1/-1` 语义、预览探针；移除同版本跳过测试。
- 文档更新：`docs/MODULES.md`、`docs/DRIVER_FLASH.md §8`、
  `docs/HARDWARE_TESTS.md §3.11–§3.13/§11/§12`、`docs/TESTING.md`、
  `docs/TASKS.md`。

### 验证

- 实机只读预览：`motor-enable-states` 字段可用，当前 `enabled_axes=[]`；
  设备 7 轴已全部 `5.0.18`（非本工具全轴路径产生），计划 `SKIPPED`、零写操作。
- 实机反例：机械臂使能时以目标 `5.0.19` 执行实际全轴命令，1.5s 内返回
  `DEVICE_NOT_DISABLED`（明确列出轴 1..7），未上传、未烧写、未重启。
- 本工具全轴写路径仍未端到端验证，H18 保持 `[~]`；需选择不同的同 major
  目标才能让本工具进入写阶段。

## v1.50 — 2026-12-04

主题：H18 Servo 全轴升级测试脚本。

### 变更

- 新增 `scripts/hardware_servo_full_upgrade.py`：直接复用生产
  `run_upgrade()`，只启用 servo，按 `ServoUpgrader` 的 `1..axis_count`
  逐轴烧写全部关节。
  - `--preview-only`：本地资源、身份、版本、计划与轴清单；
  - 实际烧写必须同时提供 `--confirm-version`、`--allow-full-axis-write`
    与 `--ack-platform-recovery`；缺少任一参数返回 `2`，不连接设备；
  - 预览显示 `axes_to_flash` 与 `axes_already_at_target`，并明确生产路径
    会重新烧写已达标轴；
  - 失败后生产编排停止当前设备，不重试、不继续烧剩余轴、不自动重启；
    操作员手动重启控制器恢复驱动/服务，仍不行再硬重启（H23）；
  - 成功后最多重启一次并复检全部轴。
- 新增 `tests/unit/test_hardware_servo_full_upgrade.py`（20 例）：覆盖计划
  契约、轴数校验、授权前置、生产批次接线、失败/取消与 CLI。
- 2026-12-04 真机只读预览通过：计划 `servo READY`、目标 `5.0.18`、
  `axes_to_flash=[1..7]`、`axes_already_at_target=[1]`、零写操作。
- **全轴实际烧写未执行**；H18 保持 `[~]`。
- `docs/HARDWARE_TESTS.md` 新增 §3.11、§12；`docs/TESTING.md`、
  `docs/TASKS.md` 补充脚本用法。

## v1.49 — 2026-12-04

主题：H18 Servo 单轴真机烧写通过（axis 1，5.0.19 → 5.0.18）。

### 验证结果

- 命令：
  `python scripts/hardware_servo_single_axis.py --axis 1
  --confirm-version 5.0.18 --allow-servo-write --ack-platform-recovery --json`
- 计划 `servo READY 5.0.19 → 5.0.18`，包唯一解析；设备锁获取成功。
- `flash`：board 1 退出码 0、`ALL_SUCCEED_FLAG:T`、Ymodem
  “Transmission successful”、`Programming Completed Successfully!`。
- 重启：`attempted=true`、`ready=true`、等待 57.7s。
- 首次复检 `get_servo_version(1)` 返回 code 10（机械臂未使能），脚本退出 1；
  烧写与重启本身成功。
- 操作员授权使能后 strict smoke 通过：axis 1=`5.0.18`，axis 2..7=`5.0.19`；
  firmware `2.8.2`、studio `2.8.0`、end_io `3.1.7`、safe `5.6.15`、
  pwr `5.6.11`。
- 未触发 H23 恢复流程。设备处于混合 servo 版本；完整 7 轴烧写未执行，
  H18 记 `[~]`。
- `docs/HARDWARE_TESTS.md` 新增 §3.10 并更新 H18/H23、§11；
  `docs/TASKS.md` 记录单轴结果。

## v1.48 — 2026-12-04

主题：H18 Servo 单轴烧写脚本与只读预览（实际烧写待 H23）。

### 变更

- 新增 `scripts/hardware_servo_single_axis.py`：用生产 `ControllerFlashTool`
  只烧写 1 个关节，作为完整 7 轴路径之前的缩小爆炸半径测试；生产
  `ServoUpgrader` 不变。
  - `--preview-only`：本地资源、身份、版本、计划与所选轴校验；不加锁、
    不上传、不烧写、不重启；
  - 实际烧写必须同时提供 `--axis`、`--confirm-version`、
    `--allow-servo-write` 与 `--ack-platform-recovery`；缺少任一参数返回
    `2`，不连接设备；
  - 成功后按生产语义重启一次并复检所选轴，其它轴必须保持原版本；
  - 失败后不重试、不恢复驱动/服务、不重启；`--ack-platform-recovery`
    要求操作员确认 H23 书面恢复步骤已到位；
  - 成功后设备处于混合 servo 版本，需尽快执行完整 7 轴升级或把该轴烧回。
- 新增 `tests/unit/test_hardware_servo_single_axis.py`（24 例）：覆盖计划
  契约、轴范围、授权前置、单板烧写、失败停止、重启失败、复检与 CLI 接线。
- 新增 `.h18_config.ini`：只启用 servo，目标 `5.0.18`（当前 `5.0.19`）。
- 2026-12-04 真机只读预览通过：本地资源通过，计划 `servo READY
  5.0.19 → 5.0.18`，唯一包 `ServoGD32F425App_V5.0.18_debug_20261028.bin`
  （122092 bytes），七轴版本可读，目标轴 1，零写操作。
- **H18 实际烧写未执行**。H23 恢复流程已于同日确认：失败即停、不继续烧
  剩余关节；操作员手动重启控制器恢复驱动/服务；仍不行再硬重启。脚本的
  `--ack-platform-recovery` 与该失败处理文案已同步更新。
- `docs/HARDWARE_TESTS.md` 新增 §3.9、§11，H23 由 `[!]` 改为 `[ ]`（流程
  已确认、失败场景未触发）；`docs/TESTING.md`、`docs/TASKS.md` 补充脚本
  用法与恢复流程。

## v1.47 — 2026-12-04

主题：H12 全部跳过路径脚本与真机验证。

### 变更

- 新增 `scripts/hardware_all_skipped.py`：验证生产编排在六项均已达目标时的
  全部跳过路径。
  - 先用生产 `PreflightService` 构建计划，强制要求全部启用模块均为
    `SKIPPED`、目标与配置一致、`requires_reboot=false`；任一不满足返回 `2`，
    不调用生产批次；
  - 用与 `api._build_batch_manager()` 相同的组件运行批次，并把真实会话包进
    只读代理：`acquire_upgrade_lock` / `upload_file` / `reboot` 被调用即记录
    并抛错，保证即使计划在预检后变化也不会写设备；
  - 批次前后读取内核 `boot_id` 与锁文件，要求 `boot_id` 不变、锁不存在；
  - `--preview-only` 只做预检与批次前环境读取。
- 新增 `tests/unit/test_hardware_all_skipped.py`（19 例）：覆盖计划契约、
  只读代理、批次结果、重启/锁残留/写入口拦截、异常路径与 CLI 接线。
- 新增 `.h12_config.ini`：六项全部启用，目标等于当前版本。
- 2026-12-04 真机验证通过：`192.168.1.76` 计划六项全部 `SKIPPED`，生产批次
  返回 `NO_UPGRADE_REQUIRED`，六个模块均 `SKIPPED`，退出码 `0`；
  `boot_id` 前后一致、锁文件前后均不存在、只读代理 `blocked` 为空，
  `writes_performed=false`。
- `docs/HARDWARE_TESTS.md` 新增 §3.8、§10，H12 状态改为 `[x]`；
  `docs/TESTING.md`、`docs/TASKS.md` 补充脚本用法。

## v1.46 — 2026-12-04

主题：H8 Studio 失败回滚注入脚本与真机验证。

### 变更

- 新增 `scripts/hardware_studio_rollback.py`：用可恢复的故障注入验证
  `StudioInstaller` 的失败回滚分支。
  - 把 `/home/uf/install_studio.sh` 预先建成目录，使生产安装器在
    `backup_software` 之后的 `upload_script` 步骤失败，触发 `_rollback()`；
  - `--preview-only` 只读检查计划 `READY`、`software-bak` 与注入路径不存在；
  - 实际注入必须同时提供 `--allow-rollback-test` 与 `--confirm-version`；
  - 失败后不自动重启、不自动恢复、不删除 `software-bak`；注入目录只用
    `rmdir` 清理。
- 新增 `tests/unit/test_hardware_studio_rollback.py`（16 例）：覆盖预检拒绝、
  注入顺序、失败阶段匹配、回滚判定、清理、异常路径、CLI 授权与版本确认。
- 新增 `.h8_rollback_config.ini`：只启用 studio、目标 `2.8.2`。
- `docs/HARDWARE_TESTS.md` 新增 §3.7、§9；`docs/TESTING.md`、
  `docs/TASKS.md` 补充脚本用法。
- 2026-12-04 真机验证通过：注入后批次返回 `TRANSFER_FAILED`，生产回滚恢复
  `software`，关键文件大小与基线完全一致，`software-bak` 不存在，注入目录与
  上传包已清理，失败路径未重启。人工重启并授权使能后，`hardware_smoke.py
  --strict` 通过：Studio `2.8.0`、firmware `2.8.2`、servo 7×`5.0.19`、
  end_io `3.1.7`、safe `5.6.15`、pwr `5.6.11`。

## v1.45 — 2026-12-04

主题：H8 Studio 安装联调脚本固化。

### 变更

- 新增 `scripts/hardware_studio_upgrade.py`：两阶段执行 H8。
  - `--preview-only`：连接、识别、读版本、构建计划；不获取设备锁、不上传、
    不安装、不重启。
  - 实际安装：必须同时提供 `--allow-studio-write` 与 `--confirm-version`，
    且确认值必须等于配置中的 studio 目标；缺少任一参数返回 `2` 且不连接。
  - 只在内存中把 `enabled_items` 收窄为 studio，配置文件不修改；实际安装
    复用生产 `run_upgrade()`，保持备份、安装、关键文件校验、写回
    `release_config.json`、失败回滚、最多一次重启、复检与备份清理的既有语义。
- 新增 `tests/unit/test_hardware_studio_upgrade.py`（13 例）：覆盖配置收窄、
  只读预览、`SKIPPED` 不写、计划含其它模块时拒绝、预览阻断映射、实际安装
  接线、目标版本确认与 CLI 授权前置。
- `docs/HARDWARE_TESTS.md` 新增 §8 与 §3.5；H8 状态改为 `[x]`。已用
  `xarmstudio-aarch64-2.8.0.tar.gz` 在 `192.168.1.76` 完成
  `2.8.2 → 2.8.0` 同 major 降级安装：预览 `READY`、关键文件齐全、备份与
  安装成功，重启后 `read_studio_version()` 返回 `2.8.0`。自动六类复检因
  机械臂未使能（servo `status=3`、code 10）失败，脚本退出 `1`；人工使能后
  `hardware_smoke.py --strict` 复检通过，六类版本全部可读且 Studio 为目标值。
  安装前的三次预览/跳过路径均为零写操作。
- H9 已执行：复检通过后调用生产 `StudioInstaller.cleanup_backup()`，
  `succeeded=True`、`exit=0`，`software-bak` 已删除；Studio 仍为 `2.8.0`，
  `software` 目录无变化。
- `release_config.json` 仍是包内损坏 JSON（缺逗号），安装器没有可用基线，
  未写回 `version`；该步骤只记警告，Studio 版本改由 WebSocket 复检。
- 本次唯一一次重启同时应用了 12:23 已落盘但尚未重启的固件 `2.8.2`；
  安装前运行版本仍是 `2.7.1`。
- `docs/TESTING.md`、`docs/TASKS.md` 补充脚本用法。
- 新增 `.h8_config.ini`：只启用 studio、目标 `2.8.0`，作为脚本默认测试配置。
- 脚本默认值指向 H8 测试台：`--ip 192.168.1.76`、`--config .h8_config.ini`；
  两者仍可显式覆盖，实际写操作仍要求 `--confirm-version` 与
  `--allow-studio-write`。

## v1.44 — 2026-12-04

主题：H7 固件安装联调脚本固化。

### 变更

- 新增 `scripts/hardware_firmware_upgrade.py`：两阶段执行 H7。
  - `--preview-only`：连接、识别、读版本、构建计划；不获取设备锁、不上传、
    不安装、不重启。
  - 实际安装：必须同时提供 `--allow-firmware-write` 与 `--confirm-version`，
    且确认值必须等于配置中的 firmware 目标；缺少任一参数返回 `2` 且不连接。
  - 只在内存中把 `enabled_items` 收窄为 firmware，配置文件不修改；实际安装
    复用生产 `run_upgrade()`，保持加锁、上传、安装、失败即停、最多一次重启、
    复检的既有语义。
- 新增 `tests/unit/test_hardware_firmware_upgrade.py`（12 例）：覆盖配置收窄、
  只读预览、`SKIPPED` 不写、计划含其它模块时拒绝、预览阻断映射、实际安装
  接线、目标版本确认与 CLI 授权前置。
- `docs/HARDWARE_TESTS.md` 新增 §7；H7 行与 §3.4 补充脚本引用。已在
  `192.168.1.76` 用 `--preview-only` 复跑：XS1305 + DG1000、固件 `2.7.1`、
  配置目标 `2.8.2`、计划 `READY`、包解析成功、零写操作。
- `docs/TESTING.md`、`docs/TASKS.md` 补充脚本用法。
- 新增 `.h7_config.ini`：只启用 firmware、目标 `2.8.2`，作为脚本默认测试配置。
- 脚本默认值改为 H7 测试台：`--ip 192.168.1.76`、`--config .h7_config.ini`；
  两者仍可显式覆盖，实际写操作仍要求 `--confirm-version` 与
  `--allow-firmware-write`。

## v1.43 — 2026-12-04

主题：H7 固件安装真机验证与两个缺陷修复。

### 修复

- `upgrades/firmware/installer.py`：上传安装脚本强制 LF（`newline="\n"`）。
  Windows 默认 CRLF 会让远端 shebang 变成 `/bin/bash^M`，脚本以 126
  退出、固件未安装。新增回归测试。
- `devices/dg1000/session.py`：`reboot()` 改为
  `runner.run("reboot", sudo=True)`，由传输层注入 sudo 密码；原先直接
  执行字符串 `"sudo reboot"` 不会注入密码，重启静默失败。
- 重启恢复增加 boot_id 校验：重启前读取
  `/proc/sys/kernel/random/boot_id`，`wait_until_ready()` 只有在重连后
  看到不同 boot_id 时才返回 `True`；设备仍可达但 boot_id 未变即判未恢复。
  新增 2 个单元测试。

### 真机

- 2026-12-04 XS1305（`192.168.1.76`）`2.8.2 → 2.7.1` 降级安装通过：
  安装脚本退出码 0，重启后 SDK 报告 `2.7.1`，六类版本在人工使能后全部
  可读。
- H11 自动化复检因重启后机械臂未使能而失败，记 `[~]`；复检前置使能
  要求写入 `docs/UPGRADE_FLOW.md §9`。

## v1.42 — 2026-12-04

主题：H6 设备锁联调脚本固化。

### 变更

- 新增 `scripts/hardware_lock_smoke.py`：验证 `/run/xarm_upgrade.lock` 的
  加锁/释放、`/tmp` 暂存、HELD/FOREIGN/STALE/UNREADABLE 阻断与
  "残留锁不自动删除"。必须显式传 `--allow-lock-write`；初始锁不是
  `ABSENT` 时立即停止，只清理脚本自己写入的锁。
- 新增 `tests/unit/test_hardware_lock_smoke.py`（8 例）：用内存假设备覆盖
  全部锁状态、初始锁保护、清理计数与 CLI 授权前置。
- `docs/HARDWARE_TESTS.md`：新增 §6 脚本用法；§3.3 记录脚本真机复跑结果
  （19 项通过）。
- `docs/TESTING.md`、`docs/TASKS.md` 同步。

## v1.41 — 2026-12-04

主题：升级门禁收紧为 XS1305 + DG1000。

### 变更

- `domain/policies/identity.py` 新增 `ensure_upgrade_supported()`：只有
  `ArmModel.XS1305` + `ControllerModel.DG1000` 允许进入升级；XF1305/XI1305
  仍可被身份读取，但一律阻断。
- `application/preflight_service.py`：`build_plan()` 在读身份之后、读版本
  之前调用该门禁；任何非目标机型不会读取版本、解析包或进入写操作。
- 测试：`test_identity.py` 增加门禁单元测试；`test_build_plan.py` 增加
  XF1305/XI1305 在计划阶段被阻断的测试。
- `docs/UPGRADE_FLOW.md §3`、`docs/HARDWARE_TESTS.md` 同步说明：XS1303、
  UF850 等非目标组合与 XF/XI1305 一样不得升级。

## v1.40 — 2026-12-04

主题：SSH 密码改为固定值，不再读取环境变量。

> **这是项目负责人的明确决策，有意覆盖 AGENTS.md 第 12 条（不得记录凭证）
> 与第 17 条（不得移植硬编码密码）。密码现在存在于源码中；对外分发前应先
> 轮换。边界说明见 `docs/CONFIGURATION.md`。**

### 变更

- `infrastructure/ssh/credentials.py`：`NEW_FIRMWARE_PASSWORD` /
  `LEGACY_FIRMWARE_PASSWORD` 固定值；`resolve_password(*, new_firmware)` 不再
  接受 `SshConfig` 或 `environ`；`select_password_env` 改为 `select_password`。
- `config/models.py`：`SshConfig` 只保留 `port`、`username`。
- `config/loader.py`：`[ssh]` 只接受 `port`、`username`；`password_env*` 不再
  被接受；配置仍拒绝 `password` / `secret` / `token` 等键。
- `devices/dg1000/session.py`、`devices/device_factory.py`：删除 `environ`
  传递链；`SessionOptions` 不再携带密码相关字段。
- 守卫调整：`test_legacy_defect_regressions.py` 现在要求密码字面量**只能**
  出现在 `credentials.py` 的两个 `*_PASSWORD` 常量里；其它源码出现密码值或
  `password=` 关键字实参仍然失败。
- 文档：`docs/CONFIGURATION.md`、`docs/TASKS.md`、`docs/REUSE_MAP.md`、
  `docs/HARDWARE_TESTS.md` 同步。

### 保留的防线

- 密码不进 INI；加载器继续拒绝密码类配置键。
- 传输层、异常、日志和 `repr(session)` 继续脱敏。
- 生产源码扫描确认固定密码值只出现在 `credentials.py`。

## v1.39 — 2026-12-04

主题：真机核验执行表与只读联调脚本。

### 变更

- 新增 `docs/HARDWARE_TESTS.md`：H1–H42 真机核验项，按 L0 只读 / L1 写操作 /
  L2 驱动烧写 / L3 故障注入 / L4 型号矩阵分级，含前置条件、通过判据、
  阻塞项与逐次记录模板。
- 新增 `scripts/hardware_smoke.py`：真机只读联调（H1–H5）。只调用
  `connect` / `read_architecture` / `read_identity` / `read_versions` /
  `read_strict_versions`，可选 `--plan` 用真实包构建计划。
- 新增 `tests/unit/test_hardware_smoke.py`（9 例）。
- `docs/TESTING.md`、`docs/TASKS.md` 增加指向。

### 只读的边界是代码保证的

脚本不调用 `acquire_upgrade_lock`（加锁会在 `/run` 写文件）、不调用
`upload_file`、`execute_command`、`reboot`、`wait_until_ready`。测试里的
假会话把全部写接口实现成 `AssertionError`，脚本一旦触碰写路径，测试立即失败。

### 退出码区分

必需项（连接、架构、身份、宽松版本读取）失败返回 `1`；缺 paramiko / xarm
SDK 等依赖返回 `2`；`--strict` 时 Studio 严格读取失败也计入 `1`。默认把
Studio 严格读取作为诊断项——它可能只是 Studio 服务未就绪，不应掩盖其余读取结果。

## v1.38 — 2026-12-04

主题：Phase 5 剩余项 —— 单设备生命周期、批次串行、复检、取消与汇总。

### 变更

- `application/upgrade_orchestrator.py`：实现 `upgrade_device()`（前置 → 加锁 → 模块 → 单次重启 → 复检 → 清理）。
- `application/batch_manager.py`：实现 `run()`（逐台串行、失败隔离、取消停止、会话关闭）。
- `application/verification_service.py`：实现重启后六类版本复检。
- `application/result_service.py`：新增 `success_device` / `no_upgrade_device` / `device_for_error`，失败类结果可带模块明细。
- `upgrades/base.py`：新增可选的 `cleanup_after_verification()` 钩子；Studio 覆盖以清理 `software-bak`。
- `domain/models/results.py`：`BatchResult` 增加 `cancelled`。
- `api.py`：`run_upgrade(..., cancellation=...)` 可选参数；CLI 安装 SIGINT 处理器。
- `cli.py`：输出逐模块状态、复检版本、错误码与批次警告。
- 新增 `tests/unit/test_upgrade_orchestrator.py`（17 例）、`test_verification_service.py`（17 例）、`test_batch_manager.py`（14 例）、`test_cancellation_service.py`（4 例）。

### 为什么取消要进 BatchResult

取消时未尝试的 IP 根本不在 `devices` 里。若 `succeeded` 仍只检查"所有已尝试设备都成功"，在"第一台成功、第二台尚未开始就取消"时批次会返回 0。新增
`cancelled` 字段后，`succeeded` 要求 `not cancelled`——与 `UPGRADE_FLOW.md §7`
"存在异常跳过返回 1"一致。

### 取消只设标志

SIGINT 处理器只翻转令牌。`raise_if_cancelled()` 只在模块边界、获取锁前、重启下发前调用。`flash.py` 在远端运行，客户端中断不会停止它；在烧写途中抛异常只会让本地状态与设备状态脱节。当前模块执行完毕后，下一个安全边界停止。

### 复检的两个读取入口

Studio 启用时用 `read_strict_versions()`：Studio 读不到不能当作"无需升级"。Studio 禁用时用 `read_versions()`：一个禁用模块的读取失败不应让整台设备失败。这个区别如果不写下来，后面很容易被"统一成严格读取"顺手改掉。

### Studio 备份的清理时机

`software-bak` 是失败时唯一的回滚点，安装阶段必须保留。复检通过后由编排层调用新增的 `cleanup_after_verification()` 钩子删除。清理失败只记警告（设备已复检通过），但备份残留会阻断下一次 Studio 安装——所以警告必须显示给操作员。

## v1.37 — 2026-12-04

主题：Phase 5 第一项 —— 固定顺序编排。

### 变更

- `application/device_upgrade_runner.py`：实现 `run(session, request, plan, *, cancellation)`。
- `application/models.py`：新增 `ModuleRun`、`DeviceUpgradeRun`。
- `domain/models/upgrade.py`：`UpgradePlan` 增加 `versions` 快照。
- `domain/enums/errors.py`：新增 `MODULE_INSTALL_FAILED`。
- `domain/exceptions.py`：新增 `ModuleInstallError`；`UpgradeError.code` 改为可实例覆盖。
- 新增 `tests/unit/test_device_upgrade_runner.py`（18 例）。

### 顺序只来自计划

runner 不读配置的 `items`，也不按 `UPGRADE_ORDER` 重排——它照 `UpgradePlan.items`
的顺序执行。测试里用手工构造的逆序计划锁住这一点：如果 runner 偷偷重排，测试
会看到 `[firmware, pwr]` 而不是计划里的 `[pwr, firmware]`。

### 失败不抛异常

`run()` 返回 `DeviceUpgradeRun(modules, failure)` 而不是抛异常。异常里没有
"是哪个模块失败"的信息，而调用方必须知道这个才能写设备状态和批次汇总。
`UpgradeCancelled` 是唯一的例外语义：模块记 `STOPPED`，调用方据此把设备记为
`STOPPED` 而不是 `FAILED`。

### 版本快照随计划传入

`UpgradeContext` 需要 `DeviceVersions`（End IO 判定 Boot ID、报告记录安装前
版本）。这些值来自计划阶段的那次读取，安装阶段**不重新读设备**——重读会产生
第二个版本来源，计划与实际执行就可能对不上。

### 错误码不被压平

`ModuleInstallError.code` 是实例属性，保留底层报告的 `error_code`。若统一成
`MODULE_INSTALL_FAILED`，批次汇总就分不清是固件安装失败还是驱动烧写失败。

## v1.36 — 2026-12-04

主题：Phase 4 —— 四个驱动升级器接线。

### 变更

- 新增 `upgrades/drivers/upgrader_base.py`：`DriverUpgrader`（四个模块共用的外观层）。
- `upgrades/drivers/servo/upgrader.py`：板号 `1..axis_count`，逐轴。
- `upgrades/drivers/end_io/upgrader.py`（板号 9）、`safe/`（10）、`pwr/`（11）。
- `upgrades/drivers/flash_tool.py`：BIN 按远端名去重上传。
- 新增 `tests/unit/test_driver_upgraders.py`（22 例）；`test_flash_tool.py` 增加 3 条去重测试。

六个模块的升级器至此全部接线，注册表里不再有任何 `NotPortedUpgrader`。

### 修掉一处重复上传

`flash()` 原先对每个 `BoardRequest` 都调用一次 `_upload_bin`。7 个关节共用
同一个 `uf_servo_app.bin`，于是同一份文件被上传了 7 次。现在按远端名去重，
但**烧写调用次数不变**——每块板仍各执行一次 `flash.py`。测试同时锁定这两点：

```python
assert len(servo_uploads) == 1      # 只传一次
assert len(flash_calls) == 7        # 仍烧 7 次
```

### 为什么每个模块单独调用一次 `flash()`

`flash.py` 每次调用都会执行完整的驱动切换：

```text
kill -9 xArmX3-controler
kill -9 UserProgramServer
rmmod amba-pl011
insmod <内核匹配的 .ko>
chmod 0666 /dev/ttyAMA{1..4}
```

若把四类板合并成一次会话，所有板卡会在**同一次**切换后连续烧写。中途失败时，
现场停在"驱动已切换、服务已停止"，且无法区分是哪块板造成的。按模块分开调用后，
失败边界与报告边界一致（`DRIVER_FLASH.md §8`）。

代价是每个模块重新上传/解压一次工具归档。这是有意的：让"工具准备"和"烧写"
处在同一个事务里，避免出现"用的是上一轮留下的旧工具"这种状态。

### 不实现 Boot / Ymodem / 驱动切换

这三项在归档内 `flash.py` 里已经实现且经生产验证。客户端再实现一份等价逻辑
既没有验证来源，又会与归档版本漂移。客户端只做两件事：调用，以及判定结果。

结果判据保持三条同时成立：`ALL_SUCCEED_FLAG:T`、退出码 0、无失败的
`SINGLE_SUCCEED_FLAG`。退出码单独不足以判断——`flash.py` 的 `__main__`
没有 `sys.exit(succeed)`，烧写失败时退出码仍是 0。

### Servo 的报告不编造单一版本

Servo 是多轴模块，没有"当前版本"这一个值。逐轴版本在计划的
`UpgradeItem.axis_versions` 里；`InstallReport.version_before` 保持 `None`，
而不是挑第一个轴的值——那会让报告看起来像整个模块是同一个版本。

### 测试

```text
python scripts/check.py
636 passed
ruff / format / mypy 全部通过
```

### 未验证

**未在真机执行任何烧写。** 全部使用假会话；`flash.py` 的行为来自静态阅读归档源码。

Phase 4 的验收标准是"协议模拟测试、故障注入和目标硬件测试全部通过"——
后两项**未完成**。故障注入需要真实控制器来观察驱动切换后的状态；
目标硬件测试需要维护窗口。这两项不能靠单元测试替代。

## v1.35 — 2026-12-04

主题：Phase 3 —— 统一升级器接口接线（Firmware、Studio）。

### 变更

- `upgrades/base.py`：`BaseUpgrader.install()` 增加 `device` 参数；移除 `read_current_version()` 与 `resolve_package()`。
- `upgrades/firmware/__init__.py`：`FirmwareUpgrader` 改为 `BaseUpgrader` 实现，转交 `FirmwareInstaller`。
- `upgrades/studio/installer.py`：`StudioUpgrader` 同上，转交 `StudioInstaller`。
- 新增 `tests/unit/test_firmware_upgrader.py`（6 例）、`tests/unit/test_studio_upgrader.py`（5 例）。
- `tests/unit/test_ordering.py`：占位模块断言从 `read_current_version()` 改为 `install()`。

### 为什么改接口

`BaseUpgrader.install(context, package)` 最初不带设备会话——当时还没有任何连接实现，
签名是"先写骨架"的产物。Phase 2.5 补上真实会话后，这个签名成了硬伤：

* 升级器拿不到会话，就无法执行任何远端操作；
* 编排层只能绕过接口直接调 `XxxInstaller`；
* `ARCHITECTURE.md §6` 的"所有升级模块实现统一接口"因此名存实亡。

这是**接口契约变更**，按 AGENTS.md 需要显式告知：`install()` 现在接收
`DeviceSession`，`read_current_version()` / `resolve_package()` 已删除。

### 为什么删掉两个方法

版本读取与选包已由 `PreflightService.build_plan()` 统一完成（Phase 2 的
`PackageResolver`）。保留 `read_current_version()` 等于给每个模块开一条
"自己再读一遍"的隐路径——两处读取必然产生两个版本来源，而升级决策只应
基于计划里那一份。

### 升级器剩下的唯一职责

不重启控制器。安装器已经返回结构化 `InstallReport`，在升级器里再包一层
"检查结果"只会变成同义反复。测试用"访问 `reboot` 即抛错"的替身固定这条约束。

### Studio 的备份时机

有测试确认安装阶段**不调用** `cleanup_backup()`。`software-bak` 是唯一的回滚点，
只能在重启复检通过后清理；提前删掉，失败时就无处可回。

### 测试

```text
python scripts/check.py
612 passed
ruff / format / mypy 全部通过
```

### 未验证

**未在真机执行任何安装。** 固件与 Studio 的安装器都只在本机沙箱预演过脚本
（`test_rehearse_install_script.py`、`test_studio_script_rehearsal.py`），
不证明真机上的 `/bin/sh`、`sudo`、`chmod`、现有软链状态与沙箱一致。

## v1.34 — 2026-12-04

主题：真实设备会话（`Dg1000DeviceSession` + `Dg1000DeviceFactory`），Phase 3 前置。

### 变更

- 新增 `devices/dg1000/session.py`：`Dg1000DeviceSession`、`SessionOptions`、`default_sdk_factory`。
- `devices/device_factory.py`：新增 `Dg1000DeviceFactory`、`default_client_id`；`PendingDeviceFactory` 保留为显式占位。
- `api.py`：`_build_batch_manager()` 改用 `Dg1000DeviceFactory`。
- `domain/ports.py`：`DeviceSession` 增加 `read_strict_versions()`。
- `devices/lock.py`：新增 `LockState.FOREIGN`、`client_id` 感知判定、`/tmp` 暂存、三项比对释放。
- 新增 `tests/unit/test_device_session.py`（36 例）、`tests/unit/test_device_factory.py`（10 例）。

### 为什么需要这一项

Phase 2 的验收对象是 Mock 会话。但 Phase 3/5 的 `DeviceUpgradeRunner`、`UpgradeOrchestrator`、
`VerificationService` 全都需要一个能连 SSH/SDK 的真实会话——没有它，那些模块只能继续占位。

### 旧项目的连接层是空的

`gl.py:51` 建了一个 `XArmAPI(do_not_open=True, ...)` 全局单例，而 `robot_handler.py:424-457`
里真正的 `xarm.connect()` 调用**整段被注释掉**，`robot_handler.py:38` 的构造也被注释。
旧项目实际依赖某个外部前提（工装环境里已有连接），本项目不能继承这种假设。

所以会话是**新写**的：先 SSH（用于 `uname -m`、上传、命令），再 `XArmAPI(ip).connect()`（用于版本读取）。

### 会话契约

| 方法 | 行为 |
|---|---|
| `connect()` | 探测 18330 选密码环境变量 → SSH → SDK；失败回滚，不留半连接 |
| `read_architecture()` | `uname -m`，并与 18330 探测做单向交叉校验 |
| `read_identity()` | 必须先读过架构；身份快照架构不符即阻断 |
| `read_versions()` | Studio 失败只记 warning（计划阶段） |
| `read_strict_versions()` | 任何失败都抛（重启后复检） |
| `reboot()` | 先释放锁 → `sudo reboot` → **丢弃全部会话状态** |
| `wait_until_ready()` | TCP 22 → SSH `true` → 18333 → SDK，成功后重建连接 |
| `acquire/release_upgrade_lock()` | 见下 |

`reboot()` 丢弃状态是必须的：`RebootService` 靠"`wait_until_ready()` 必须重新建立连接"
来区分"重启很快"与"从未重启"。如果会话在重启后仍然有效，这个区分就失去了。

### 设备锁：一个必须当场修掉的语义错误

`UpgradeLock` 原来按 `is_pid_alive(pid)` 判定锁是否被占用。写会话时发现这不成立：

- 本工具运行在操作员电脑上，**设备上没有对应进程**；
- 若锁记录设备侧 PID，本机无从核实；
- 若锁记录本机 PID，换一台机器读锁时无法判断。

`ARCHITECTURE.md §7` 只规定"记录 PID"和"必须检查持有进程"，没说 PID 属于哪一侧。
经确认，采用**本机 PID + `client_id`**，并新增 `LockState.FOREIGN`：

```text
锁不存在                     → ABSENT（可获取）
内容不可解析                 → UNREADABLE（拒绝）
client_id 与本机不同          → FOREIGN（拒绝，附 client_id 供人工核对）
本机 pid 仍存活               → HELD（拒绝）
本机 pid 已退出               → STALE（拒绝，不自动删）
```

`FOREIGN` 不做任何 PID 判断——跨机器的 PID 没有意义，拿它去 `os.kill` 只会得到
偶然相同进程的误导性结论。

`release()` 相应改为比对 `pid` + `task_id` + `client_id` 三项。

### 顺带修掉的两个真机上必然失败的实现

1. **暂存文件写在 `/run/xarm_upgrade.lock.tmp`**：`/run` 属 root，SFTP 以 `uf` 身份
   写不进去。改到 `/tmp`，再用 `sudo mv` 移到正式路径。
2. **`reboot()` 不释放锁**：重启会丢弃会话状态，不先释放就在设备上留下永久死锁，
   下次升级被 `STALE` 阻断且操作员不知道原因。已改为先释放；释放失败不阻止重启，
   但记入 `lock_release_error` 供编排层上报——静默丢弃会让问题在下一轮才爆发。

### 测试

```text
python scripts/check.py
601 passed
ruff / format / mypy 全部通过
```

### 未验证

**未连接任何真实设备。** 测试全部使用假传输、假 SDK、假 Studio 读取。
已验证的是"各适配器被正确串起来"，**不证明**：

- `XArmAPI(ip).connect()` 在 DG1000 + XS1305 上的实际行为；
- `get_servo_version(i)` 逐轴读取在真实急停/使能状态下的返回；
- 18333 Studio WebSocket 在目标固件上的可用性；
- `sudo mv` 把锁从 `/tmp` 移到 `/run` 是否需要额外权限。

这些必须在首次实机只读联调时确认。

## v1.33 — 2026-12-03

主题：Phase 2 第四项 —— `PreflightService.build_plan()`，Phase 2 收尾。

### 变更

- `application/preflight_service.py`：`build_plan()` 由占位实现改为真实实现。
- `domain/models/upgrade.py`：`UpgradeItem` 新增 `axis_versions`；`UpgradePlan` 新增 `notes`。
- 新增 `tests/mocks/device_session.py`：`ReadOnlyDeviceSession`，写操作即断言失败。
- 新增 `tests/unit/test_build_plan.py`（25 例）。

### 流程

```text
connect → read_architecture → read_identity → read_versions
        → 逐模块判定（固定顺序）→ 解析唯一包 → requires_reboot
```

* 架构只接受 aarch64；身份快照里的架构与 IP 必须与本次会话一致。
* 目标版本全部来自配置，不从包名反推。
* 模块顺序在计划层用 `canonical_order` 再规范化一次——`AppConfig` 是公开模型，
  调用方可能绕过配置加载器直接构造它。
* **不获取设备锁**：锁保护写操作阶段，计划阶段只读。

### 为什么这是重写而不是移植

旧项目没有"计划"这一层。它由 UI 勾选直接驱动六个独立分支
（`robot_test_cmd.py:240-337`、`894-932`），从未生成可审查的计划对象，
也没有"先构建、后执行"的边界。`build_plan` 是新增的能力；但每个判定依据
（`assess_version`、`PackageResolver`、`canonical_order`）都落在已移植的模块上。

### Servo 多轴

* 轴数由 `device.axis_count` 决定；`versions.servo` 长度不符即阻断。
  `'*.*.*'` 不代表"该轴不存在"（实机急停时也返回该值）。
* 任一轴跨 major 即阻断；只有**所有轴**都等于目标才 SKIPPED。
* 轴版本不一致时 `current_version` 保持 `None`，逐轴值放 `axis_versions`。
  让 `current_version` 显示"某个轴的值"，会在报告里造成"整个模块是一个版本"的假象。

### 正常结果不写 warnings

包结构信息（"包里有 3 个成员"、"选中哪个控制器二进制"）写入新增的
`UpgradePlan.notes`，而不是 `warnings`。这条规则上一项刚确立过一次
（预检成功消息不该出现在 warnings 里），这里保持一致：warnings 必须是
操作员真正需要看的东西，否则会被学会忽略。

### 只读性变成可执行断言

`ReadOnlyDeviceSession` 把上传、命令、重启、加锁全部实现为立即
`AssertionError`。`test_plan_building_performs_reads_only` 断言调用序列恰为
`connect → read_architecture → read_identity → read_versions`。
"不执行写操作"因此不再依赖人工检查。

### 发现的一处自身问题

初版 `build_plan` 直接遍历 `config.common.enabled_items`，默认它已被配置加载器
排序。但 `AppConfig` 是公开 dataclass，调用方可以直接构造逆序甚至重复的
`items`，从而绕过 `canonical_order`。已改为在计划层重新规范化，并补两条测试
（直接构造逆序、直接构造重复项——后者必须抛 `ConfigurationError`）。

### 范围提示

`DeviceSession` 仍只有协议与 Mock 替身，`devices/device_factory.py` 还是
`PendingDeviceFactory`。它不在 Phase 2 验收范围内，但 Phase 3/5 的
`DeviceUpgradeRunner` / `UpgradeOrchestrator` / `VerificationService` 都需要真实会话，
建议作为 Phase 3 第一项。

### 测试

```text
python scripts/check.py
555 passed
ruff / format / mypy 全部通过
```

## v1.32 — 2026-12-03

主题：Phase 2 第三项 —— PackageResolver 与包校验。

### 变更

- 新增 `upgrades/resolver.py`：`PackageResolver` / `ResolvedPackage`，统一六类模块的选包入口。
- 新增 `upgrades/firmware/package.py`：固件包结构校验（此前只有文件名匹配）。
- `application/preflight_service.py`：`--check` 现在校验固件/Studio 包内容。
- 新增 `tests/unit/test_package_resolver.py`（24 例，含 3 例真实包校验）。
- `tests/support.py` / `tests/conftest.py`：夹具改为生成结构完整的真实格式包。

### 解析顺序

目标版本可解析 → 目录存在 → 包唯一匹配（零个/多个都拒绝）→ 可读非空 →
内容与设备/版本一致 → 计算 SHA256 与大小。任一失败立即抛异常。

### 固件包校验

必须含 `xarmcontroller/` 目录、`xarmcontroller/version.txt`，以及该机型的控制器
二进制三选一（顺序与安装脚本判定一致）：

```text
xarmcontroller/xarm{axis}-type{type}-controller
xarmcontroller/xarm{axis}-controller
xarmcontroller/xArmController
```

`version.txt` 实测形如 `v2.8.2`，只剥离单个 `v` 前缀后严格解析。

### 与旧代码的三处差异

1. 旧代码在 `device_type` 缺失时按 `robot_type` 字符串猜（`xArm5`→5、`Lite6`→9、
   `850`→12）→ 改为缺失即拒绝。
2. 旧代码 `tarfile.open(path,'r')` 只支持未压缩 tar → 改用 `r:*`，与 `tar -xhf` 一致。
3. 旧代码**不校验包内版本** → 新增 `version.txt` 与目标版本比对，可发现"同名不同内容"。

### 更正一个错误结论

此前记录的"电源 BIN 与生产原件不一致（62,272 B / `2ab45a8a...`）"**不成立**。
本轮逐一重算四类驱动 BIN 的 SHA256，全部与生产工具同名原件一致
（关节 `720178fd...`、末端 `e628715e...`、安全 `c88abebf...`、电源 `5c202c5d...`）。

初版读数来自一次中途状态（期间对 `packages/driver/end_io/` 做过目录改名），无法复现。
更正记录保留在 `docs/protocol-confirmation.md §8.6`，附一条教训：**哈希比对必须能复现**，
单次读数不足以支撑"发现缺陷"的结论。

### 测试夹具修正

`tests/support.py` 的固件/Studio 包原先只写 `b"x"`。预检开始校验内容后这些夹具失效。
改为生成结构完整的真实格式包——这不是代码 bug，是夹具偷懒；用占位字节当包会让
"代码看起来有 bug"。

### 更新文件

- `src/xarm_upgrader/upgrades/resolver.py`（新增）
- `src/xarm_upgrader/upgrades/firmware/package.py`（新增）
- `src/xarm_upgrader/application/preflight_service.py`
- `tests/unit/test_package_resolver.py`（新增）
- `tests/support.py`、`tests/conftest.py`
- `docs/TASKS.md`、`docs/protocol-confirmation.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `530 passed`，ruff/format/mypy 全部通过。

### 未验证

未连接设备。包内容校验只证明"结构与自述版本一致"，不证明与设备硬件匹配
（那是 `PackageResolver` 拿到真实 `device_type` 后的事），也不证明包未被篡改
（需要签名与可信密钥发布流程，见 `docs/CONFIGURATION.md §5`）。

## v1.31 — 2026-12-03

主题：Phase 2 起步 —— 架构读取与设备锁协议。

### 变更

- 新增 `devices/dg1000/architecture.py`：SSH `uname -m` 读取架构 + 18330 单向交叉校验。
- 新增 `devices/lock.py`：设备端升级锁（`/run/xarm_upgrade.lock`）。
- 新增 `tests/unit/test_dg1000_architecture.py`（23 例）、`tests/unit/test_device_lock.py`（31 例）。
- `tests/unit/test_legacy_defect_regressions.py`：重写 `json` 守卫（见下）。

### 架构读取

- 主依据 SSH `uname -m`；`aarch64`/`arm64`/`armv8l` → ARM，`x86_64`/`amd64` → x86，
  其余（含 `armv7l`）抛 `DeviceReadError`，不猜测。
- **18330 交叉校验是单向的**：有响应 = 新固件 = ARM 控制器，与 x86_64 冲突时阻断；
  但无响应**不能**反推为 x86（老固件 ARM 控制器同样没有该服务）。
- `ensure_supported_architecture()` 显式拒绝 x86：初版只实现 ARM 路径。

### 设备锁

四态判定：锁不存在 → 可获取；内容不可解析 → 拒绝；持有进程存活 → 拒绝；
持有进程已退出 → `STALE`，**不自动清除**。

四处保守决定：

1. 内容损坏时拒绝而不删——无法识别持有者时删除等于替别人做决定；
2. `STALE` 也抛 `DeviceBusyError`，清锁需要人工确认设备状态；
3. `release()` 比对 PID 与任务 ID，锁被他人接管时拒绝删除；
4. 判定 `UNREADABLE` 时不调用 `is_pid_alive`，避免对未知内容做探测。

### 自查发现的三个问题

1. **锁内容最初用 `printf '%s' '<json>' > file` 写入**——`client_id` 含单引号就会
   破坏命令，属 AGENTS.md 第 17 条禁止的 `echo '<脚本>' > file` 同类写法。改为
   经注入的 SFTP 上传回调写入，先 `.tmp` 再 `mv`。已补回归用例：锁内容含
   `'; rm -rf /` 时，任何远程命令里都不出现该内容。
2. **旧的 `json` 守卫设计错误**：它要求 `json.loads` 实参必须是"已解码文本"，但
   `json.loads` 本身就接受 `bytes`。为让它通过我一度加了 `payload` 变量名白名单——
   正是我在别处批评过的名字匹配。已删除该规则，改为真正有意义的断言：
   `json.load` 不得直接吃 `open(...)` 的文件对象（旧缺陷 `json.load(f, encoding=)`
   的根源场景）。注入验证：`json.load(handle, encoding="utf-8")` 能被抓到。
3. `UNAME_COMMAND` 常量最初误命名为 `UNARCHIVE_COMMAND`（解档，非架构），已修正。

### 更新文件

- `src/xarm_upgrader/devices/dg1000/architecture.py`（新增）
- `src/xarm_upgrader/devices/dg1000/__init__.py`
- `src/xarm_upgrader/devices/lock.py`（新增）
- `tests/unit/test_dg1000_architecture.py`（新增）
- `tests/unit/test_device_lock.py`（新增）
- `tests/unit/test_legacy_defect_regressions.py`
- `docs/TASKS.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `506 passed`，ruff/format/mypy 全部通过。

### 未验证

未连接任何设备。`uname -m` 的实际输出、`/run/xarm_upgrade.lock` 是否可写、
`kill -0` 对 PID 复用的判定准确度均待真机确认。锁只能约束遵守同一协议的
工具，无法阻止第三方程序或人工直接操作串口。

## v1.30 — 2026-12-03

主题：Phase 1.5 第 12 项（收尾）—— 旧项目已知缺陷的集中回归守卫。

### 变更

- 新增 `tests/unit/test_legacy_defect_regressions.py`（19 例）：用 **AST 静态扫描
  + 行为断言**把 `REUSE_MAP.md §12` 的检查清单变成可执行检查。
- `docs/TASKS.md`、`docs/REUSE_MAP.md`：Phase 1.5 剩余条目勾选。
- 测试内 `sys.path.insert` + 相对导入的 hack 改为 `from tests.unit.test_studio_installer import ...`。

### 覆盖的缺陷

| 旧缺陷 | 旧位置 | 守卫方式 |
|---|---|---|
| 回滚三条命令缺逗号被拼成一条 | `remote_cmd.py:493-497` | AST 断言 `_rollback` 的 `commands` 是 3 个独立元组元素 + 行为断言三条命令顺序 |
| `json.loads(data, encoding=...)` | `remote_cmd.py:145,155`、`parse.py:299` | AST 扫描全部 `json.loads/load` 不含 `encoding` 关键字 |
| 远程命令无超时 | `ssh.py:212` | AST 扫描全部 `execute_command`/`upload_file`/`execute`/`upload` 调用必须有 `timeout_s` |
| `GLOBAL` / `gen.coroutine` / `report_que` / `distutils` | 多处 | AST 检查标识符、导入、装饰器（注释/docstring 的说明性提及允许） |
| 删除 `~/.ssh/known_hosts` | `ssh.py:162-164` | AST 检查 `remove/unlink/rmtree` 实参 + 默认 `RejectPolicy` |
| 硬编码密码 | `ssh.py:121` | AST 检查 `password` 字面量 + 密码只来自环境变量 |
| `echo '<脚本>' > file` | `firmware.py:306`、`remote_cmd.py:458` | AST 检查字符串常量（排除 docstring） |

### 守卫有效性验证

临时向源码注入 5 类违规，守卫测试全部失败（`CAUGHT`），还原后全部通过：

- `GLOBAL = object()` → 失败
- `from distutils.version import StrictVersion` → 失败
- `device.execute_command("true")`（无超时）→ 失败
- `json.loads(x, encoding="utf-8")` → 失败
- 回滚三条命令去掉逗号 → 2 例失败（AST + 行为）

### 发现并修正的自身缺陷

- 早期版本的 `test_scripts_are_uploaded_via_sftp` 用 `Path(".")` 调用 Studio 安装器，
  在仓库根目录落下了 `xarmstudio-aarch64-2.8.2.tar.gz`。已改为 `tmp_path` 并清理残留。
  这说明"测试本身也是代码，会写坏东西"。

### 更新文件

- `tests/unit/test_legacy_defect_regressions.py`（新增）
- `docs/TASKS.md`、`docs/REUSE_MAP.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `452 passed`，ruff/format/mypy 全部通过。

### 未验证

静态扫描只能证明"没有出现已知的坏写法"，不能证明"逻辑正确"。真正的行为验证
仍依赖各模块的单元测试与后续真机验收。

## v1.29 — 2026-12-03

主题：Phase 1.5 第 11 项 —— 控制器整机重启与重连等待。

### 变更

- `application/reboot_service.py`：实现 `RebootService.reboot_once_and_wait()`，
  返回 `RebootOutcome(attempted, ready, waited_s, connection_dropped, reason)`。
- 新增 `infrastructure/network/reconnect.py`：`wait_until_ready()` 有序轮询骨架 +
  `tcp_port_open()` TCP 探测。
- 新增 `tests/unit/test_reboot_service.py`（19 例）与 `tests/unit/test_reconnect.py`（22 例）。

### 关键实现决定

- **不用命令退出码判断重启是否生效**：设备重启必然断开 SSH，`sudo reboot`
  往往拿不到返回码。`EOFError`/`OSError`/`TimeoutError`/`ConnectionError`
  一律视为预期内的连接中断并继续等待；唯一判据是"能否重新连上"。
- **不重试重启**：每次调用只下发一次；等待失败即返回 `ready=False`。
- **取消边界在命令之前**：命令已发出后不中途放弃，避免留下无法确认的状态。
- **异常不吞**：只有连接类异常被当作"尚未就绪"，其它异常照常抛出。
- **轮询顺序固定**：TCP 22 → SSH → 18333 → SDK，前一项不通过不检查后一项；
  任一失败后下一轮从第一项重来，避免抖动时跳过探测。
- **有界**：除总时限外还有 10,000 次轮询上限，防止时钟不前进时忙等。

### 与旧项目的差异

旧 `reboot()`（`firmware.py:428-447`）无论结果都置 `reboot_result=True`，且
**没有等待、没有重连、没有复检**。本实现补上等待，并且不把"命令已发出"
当成"重启成功"。

### 已知限制

若 `sudo reboot` 因权限/密码失败而会话仍然存活，`wait_until_ready()` 可能
立即返回 True，本层无法区分"重启很快"与"从未重启"。真正的检测依赖 Phase 2
会话实现（`reboot()` 让会话失效、`wait_until_ready()` 新建连接），已写入
模块 docstring 与 `docs/ARCHITECTURE.md §9` 契约，不使用日志字符串匹配去猜。

### 更新文件

- `src/xarm_upgrader/application/reboot_service.py`
- `src/xarm_upgrader/infrastructure/network/__init__.py`（新增）
- `src/xarm_upgrader/infrastructure/network/reconnect.py`（新增）
- `tests/unit/test_reboot_service.py`（新增）
- `tests/unit/test_reconnect.py`（新增）
- `docs/TASKS.md`、`docs/REUSE_MAP.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `433 passed`，ruff/format/mypy 全部通过。

### 未验证

**未在真机重启控制器。** 真实重启耗时、`wait_until_ready()` 的实际可达性
判断、Studio 18333 恢复时间、SDK 重连稳定性均待维护窗口确认。

## v1.28 — 2026-12-03

主题：Phase 1.5 第 10 项 —— CRC16-Modbus 实现核对。

### 变更

- `infrastructure/serial/crc16.py`：补充来源、参数与验证方式说明；保留逐位实现。
- `tests/unit/test_crc16.py`：从 3 例扩到 40 例。

### 等价性验证（本次新增）

直接加载旧项目 `handlers/fittings/common_modules/crc16.py` 的**真实函数**逐字节比对：

- 全部 256 个单字节输入：零差异；
- 全部 65,536 个双字节输入：零差异（摘要 `baf9f39ac92af1ee0ea19bef32dedb4ca9b147214d7011574eb4614f6bc14d9f` 已写入测试）；
- 0/1/2/5/7/13/64/257/1024 字节随机样本：零差异；
- 空输入两边都是 `ffff`。

### 发现：旧实现表名与内容相反

旧文件里 `CRC_TABLE_H` 注释写"CRC 高位字节值表"，实际存的是标准 Modbus 表的**低字节**；
`CRC_TABLE_L` 存的是**高字节**。算法里两者交叉使用（`crch = crcl ^ CRC_TABLE_H[index]`），
结果正确但按名字理解会得出相反结论。本实现不复制该表，直接逐位计算。

### 测试覆盖

- 标准 Modbus 校验值 `123456789` → `37 4B`；
- 归档内 10 条旧软复位帧 + 10 条新软复位帧逐条复算（常量取自 `joint_update2.py`）；
- 旧工具黄金向量（含 `b"UFACTORY"`）；
- 穷举 65,536 个双字节输入的 SHA256 摘要，锁死多项式/初值；
- 接口约定：返回 2 字节低字节在前、接受 `bytearray`/`memoryview`、拒绝 `str`。

### 范围

本模块**不含** Boot 帧构造、串口驱动切换，也不含 Ymodem 的 CRC-CCITT（不同多项式）；
初版沿用控制器端 `flash.py`，客户端不实现 Ymodem。

### 更新文件

- `src/xarm_upgrader/infrastructure/serial/crc16.py`
- `tests/unit/test_crc16.py`
- `docs/TASKS.md`、`docs/REUSE_MAP.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `392 passed`，ruff/format/mypy 全部通过。

### 未验证

CRC 参数来自已验证代码与本仓库归档帧常量，**不是实机通信验证**。Boot 进入时序、
驱动切换、Ymodem 传输均未在真机执行。

## v1.27 — 2026-12-03

主题：Phase 1.5 第 9 项 —— 驱动板 BIN 包选择规则。

### 变更

- 新增 `upgrades/drivers/package_rules.py`：移植 `select_board_file`（`robot_test_cmd.py:511-648`）、
  `check_version`（`650-745`）、板卡前缀常量（`config.py:158-185`）与目录选择（`825-834`、`871-873`）。
- 新增 `tests/unit/test_driver_package_rules.py`（33 例）。
- `upgrades/package_rules.py`：把 `_validate_readable_package` 公开为 `validate_readable_package`。
- `application/preflight_service.py`：本地资源预检对驱动模块改用带代际子目录的路径，
  与选包规则保持一致。
- `packages/driver/end_io/xarm1350` → `xarm1305`（文档规定名；仅样本目录与测试夹具修正）。

### 关键实现决定

- **精确版本唯一匹配**：旧代码同类型多文件自动取最高版本（`540`、`563`）→ 改为零个/多个候选
  都抛 `PackageResolutionError`。
- **版本不可读即阻断**：旧代码在电源/安全版本读不到时按控制盒 SN 推断 major（`594-625`）→
  改为阻断，不用未验证信息决定写操作。
- **前缀校验**：候选文件必须以该板卡固定前缀开头；只比较 basename。
- **major 校验逐轴**：关节要求目标包 major 等于**每一个**轴的当前 major（对应 `551/575/600/628`）。
- **设备侧校验**：仅 aarch64；控制器必须 DG1000 且 SN 非占位；机械臂侧要求 SN 推导机型与设备
  快照一致且代际在 1305 范围内。
- **不移植**：`distutils.StrictVersion`、`GLOBAL`、按 SN 猜 major。
- 返回的 `Package` 带 `sha256` 与 `size_bytes`（SHA256 仅报告留痕，不作内容校验）。

### 驱动 BIN 比对（2026-12-03 更正）

本节初版记录"电源 BIN 与生产原件不一致（62,272 B / `2ab45a8a...` vs 62,280 B / `5c202c5d...`）"。
**该结论已确认不成立**：四类驱动 BIN 逐一重算 SHA256，全部与生产工具同名原件一致
（关节 `720178fd...`、末端 `e628715e...`、安全 `c88abebf...`、电源 `5c202c5d...`）。
初版读数来自一次中途状态，无法复现。更正记录见 `docs/protocol-confirmation.md §8.6`。

### 更新文件

- `src/xarm_upgrader/upgrades/drivers/package_rules.py`（新增）
- `src/xarm_upgrader/upgrades/drivers/__init__.py`
- `src/xarm_upgrader/upgrades/package_rules.py`
- `src/xarm_upgrader/application/preflight_service.py`
- `tests/unit/test_driver_package_rules.py`（新增）
- `tests/support.py`、`tests/unit/test_package_rules.py`
- `docs/TASKS.md`、`docs/REUSE_MAP.md`、`docs/protocol-confirmation.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `356 passed`，ruff/format/mypy 全部通过。

### 未验证

未连接设备，未执行任何写操作。选包规则只依据文件名与本地文件元数据；包内容（板卡型号、
兼容性）仍需 manifest 或包内元数据校验（Phase 2 `PackageResolver`）。

## v1.26 — 2026-12-03

主题：Phase 1.5 第 8 项 —— 控制器端烧写工具调用封装。

### 变更

- 新增 `upgrades/drivers/flash_tool.py`：`ControllerFlashTool.flash()` 移植自
  `xarm_new_product_tool` 的 `firmware.py:944-1180` 与归档内 `flash.py` 契约。
- 新增 `domain/policies/boot.py`：末端板 Boot ID 判定（按 major，不按首字符）。
- 流程：本地校验归档 → 上传 → `rm -rf` + `tar -xhvf ... -C /home/uf` → 逐板
  上传固定远端名 → 每板执行一次 `python3 .../flash.py <axis> <board> 0 600 [io]`。

### 关键实现决定

- **双判据**：`ALL_SUCCEED_FLAG:T` 存在且唯一 **且** 退出码 0，另查
  `SINGLE_SUCCEED_FLAG`。比生产更严格（生产看到 `T` 后不再重置、不查退出码）。
- **解压显式 `-C /home/uf`**：生产工具依赖 SSH 会话默认工作目录，这里不依赖。
- **不重试**：无任何重试循环；`flash_retry=0` 在 `UpgradeContext` 已有守卫。
- **不恢复**：不执行 `rmmod`/`insmod`/`modprobe`/`reboot`/`systemctl`，有回归测试。
- **板号 8 / 12 显式拒绝**：不在现行生产范围。
- **`io_version` 缺失即阻断**：含 9 号板时必须可解析，否则不传参数，绝不填空默认值。

### 核实到的反直觉事实

随包 `flash.py` 的 `__main__` **没有** `sys.exit(succeed)`（`flash.py:196-215`），
烧写失败时进程退出码仍为 0。因此退出码只能拦住解释器崩溃（语法错误、导入失败、
未捕获异常），**不能**证明烧写成功；唯一可用判据是 `ALL_SUCCEED_FLAG:T`，而它本身
也只表示 YMODEM 完成。已写入模块 docstring、`docs/TASKS.md` 与测试。

### 修复的旧缺陷

- 旧代码 `io_version[0] == '1'` 首字符判断：`'*.*.*'` 会被误判为新版（ID 9），
  `'10.x'` 会被误判为旧版（ID 1）。改为按解析后的 major 判定，未知 major 阻断。
- 旧 wrapper 只解析标记、不检查退出码、且看到 `T` 后不再重置为 `F`。

### 更新文件

- `src/xarm_upgrader/upgrades/drivers/flash_tool.py`
- `src/xarm_upgrader/domain/policies/boot.py`（新增）
- `src/xarm_upgrader/upgrades/drivers/__init__.py`
- `tests/unit/test_flash_tool.py`（36 例）
- `tests/unit/test_boot_policy.py`（9 例）
- `docs/TASKS.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `323 passed`，ruff/format/mypy 全部通过。

### 未验证

**未在真机执行任何烧写**。串口驱动切换（`rmmod amba-pl011` → `insmod`）、
Boot 进入时序、YMODEM 行为、`ALL_SUCCEED_FLAG` 实际输出位置、失败后现场状态
均待维护窗口确认。失败恢复仍无平台书面流程，现场只能人工处理或整机重启。

## v1.25 — 2026-12-03

主题：Phase 1.5 第 7 项 —— Studio 安装器移植。

### 变更

- 新增 `upgrades/studio/installer.py` 的 `StudioInstaller`，移植自旧项目
  `remote_cmd.py:38-113`（安装脚本）、`406-520`（`install_offline`）、`358-403`（关键文件大小）。
- 新增 `upgrades/studio/package.py`：只读、流式解析双层 tar 包，提取
  `linux/version.txt` 与 4 个关键文件大小；不解包、不写盘。
- 新增 `upgrades/studio/script.py`：安装脚本逐字移植（单独成文件以隔离
  `E501`，并有测试比对生产源码）。

### 修复的旧项目缺陷

1. **回滚命令缺逗号**：拆成三条独立命令并逐步检查退出码。
2. **备份返回值未检查**：`chown` / `mv` 任一失败立即中止。
3. **大小比对被注释**：恢复"远端大小 == 包内大小"校验，改用 POSIX `wc -c`。
4. **备份清理时机**：成功保留 `software-bak`，只由 `cleanup_backup()` 显式删除。
5. **离线安装不写 `release_config.json`**：安装后显式写回 `version`。
6. **`echo '<脚本>' > file`**：改为脚本经 SFTP 上传。
7. **`json.loads(encoding=)`**：改用 `json.loads`。

### 两处有意偏离生产工具

- 残留 `software-bak` 存在时**拒绝安装**并返回 `STUDIO_BACKUP_EXISTS`。生产每次
  无条件 `rm -rf software-bak`；若上一轮安装成功但复检失败，备份是唯一回滚点。
- 停进程不再用 `ps -aux | grep <名字>`（会匹配到 `grep` 与执行该命令的 shell），
  改为按 `$11` 可执行文件名精确匹配并排除 `sh`/`bash`/`awk`/`ps`/`grep`/`sudo`。

### 自查发现并修复的自身缺陷

- **备份建立前失败不得回滚**：此时 `software` 仍在原处，回滚的 `rm -rf software`
  会删掉现场正在使用的目录，把普通失败升级为设备不可用。现仅在
  `backup_software` 成功后回滚。
- **写回配置必须用安装前基线**：安装脚本会用包内 `config/*` 覆盖现场，而包内
  `release_config.json` 已知 JSON 损坏（缺逗号）。改为安装前先留存现场配置。
  两处都不可用时不覆盖文件，只写入 `warnings`。

### 更新文件

- `src/xarm_upgrader/upgrades/studio/{installer,package,script,__init__}.py`
- `src/xarm_upgrader/domain/enums/errors.py`（新增 3 个 Studio 错误码）
- `tests/unit/test_studio_package.py`（9 例）
- `tests/unit/test_studio_installer.py`（23 例）
- `tests/unit/test_studio_script_rehearsal.py`（4 例，本机沙箱）
- `docs/TASKS.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `276 passed`，ruff/format/mypy 全部通过。

### 未验证

版本复检仍以 WebSocket `get_studio_info` 为准，不依赖 `release_config.json`。
脚本未在真机执行：控制器上的 `/bin/sh` 行为、`sudo` 免密或密码路径、`/tmp`
空间（外层解包后内层展开约 300 MB）、`software` 目录的实际属主、`xarmdaemon`
重启行为，均需维护窗口确认。另已确认生产脚本在 `config` 目录缺失时 `mv` 失败
但仍以 0 退出，安装器靠独立的大小校验与基线留存活兜底。

## v1.24 — 2026-12-03

主题：固件安装脚本的真机前保守验证（离线沙箱预演 + dry-run 开关）。

### 变更

- 新增 `scripts/rehearse_install_script.py`：在本地临时沙箱内预演 `INSTALL_SCRIPT`，**不连接设备、不发起网络请求、不写任何生产路径**。
  - 生产脚本里的三处绝对路径（`/home/uf/install_firmware.log`、`/tmp/xarmcontroller`、`tar -C /tmp`）按固定字面量替换为沙箱路径，其余逻辑逐字保留。
  - 替换前先做白名单检查：脚本出现未覆盖的新绝对路径即报错，避免预演写到沙箱外。
  - 预演用 `bash <script> <pkg> <target> <axis> <type>` 启动，Windows 下经 `cygpath -u` 转 MSYS 路径（否则 GNU tar 会把 `C:/...` 当成远程主机）。
  - 输出退出码、包是否被删除、目标目录文件、运行文件是否存在、日志尾部。
- `FirmwareInstaller.install()` 支持 `context.dry_run`：只做身份与本地包校验，不上传、不执行命令、不要求重启复检，并在 `warnings` 中标注 dry run。
- 新增 `tests/unit/test_rehearse_install_script.py`（9 例）与 2 例 dry-run 单元测试。

### 预演结果（本机 Windows + Git Bash，未连接设备）

```text
exit_code: 0
target_files: runtime.txt, xArmX3-controler, xarm6-type6-controller
run_file_exists: True
log_tail: controller_is_exists: 1 / update ... / copy xarmcontroller run file
```

缺控制器二进制的包预演为 `exit_code: 1`、`controller is not in pack, exit`，目标目录未被写入。

### 更新文件

- `scripts/rehearse_install_script.py`（新增）
- `src/xarm_upgrader/upgrades/firmware/installer.py`
- `tests/unit/test_rehearse_install_script.py`（新增 9 例）
- `tests/unit/test_firmware_installer.py`（+2 例）
- `docs/TASKS.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `238 passed`，ruff/format/mypy 全部通过。

### 未验证

预演只证明脚本**逻辑**在当前 Git Bash / GNU tar 下可跑通。真机侧仍未执行：控制器上的 `/bin/sh` 行为、`sudo` 权限、`chmod a+x` 实际生效、`/home/uf/xArm` 现有软链/硬链状态、`xArmX3-controler` 是软链还是副本，均需维护窗口实机确认。

## v1.23 — 2026-12-03

主题：Phase 1.5 第 6 项 —— 固件安装器移植。

### 变更

- 新增 `upgrades/firmware/installer.py` 的 `FirmwareInstaller`，移植自旧项目 `firmware.py:66-153`（安装脚本）与 `262-348`（上传/执行流程）。
- 远端约定：包上传为 `/home/uf/xArm/tmp-xArmController`；脚本 `/home/uf/install_firmware.sh`；执行 `<script> <pkg> <target> <axis> <type>`；运行文件 `xArmX3-controler`。
- **修复旧缺陷**：脚本经 SFTP 上传，不再用 `echo '<脚本>' > file`（含单引号会损坏）。
- `axis` / `device_type` 强制来自 `DeviceInfo`，缺失或非正数立即拒绝，不回退配置默认值。
- 每步检查退出码；失败写入 `failure_step` 与 `error_code`，并尽力清理远端脚本。
- 新增错误码 `FIRMWARE_INSTALL_FAILED`。
- 不在此重启控制器；`requires_reboot_verification=True` 交由编排层处理。
- `FirmwareUpgrader` 保持 `BaseUpgrader` 接口不变，设备会话由 Phase 2/5 编排层注入。

### 更新文件

- `src/xarm_upgrader/upgrades/firmware/installer.py`、`__init__.py`
- `src/xarm_upgrader/domain/enums/errors.py`
- `tests/unit/test_firmware_installer.py`（新增 12 例）
- `docs/TASKS.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `229 passed`，ruff/format/mypy 全部通过。

### 未验证

安装脚本未在真机上执行；远端路径、`tar -xhf` 行为、`chmod a+x $2/xarm*-controller` 通配、以及 `xArmX3-controler` 软链/复制的实际结果需实机确认。本次仅静态移植，未连接设备写入。

## v1.22 — 2026-12-03

主题：新增「优先参考 xarm_new_product_tool 逻辑」规则；Studio 版本改为 WebSocket 读取。

### 规则变更

- `AGENTS.md` 复用规则新增第 15 条：遇到"值从哪里读""流程怎么走""接口怎么调"这类问题，先去 `D:\python\xarm_new_product_tool` 找对应实现，以它为准再决定移植或改写；不得凭 SDK 文档、经验或猜测直接下结论。
- 说明第 15 条与第 16-19 条的关系：旧项目是"它实际怎么工作"的事实来源，不是照抄对象；参考后仍须去掉框架耦合、修复已知缺陷、遵守策略变更，并以实机采样确认。
- 开发流程第 2 步加入"先查旧项目对应实现"。

### 实现修正

- **Studio 版本改为 WebSocket 读取**：`read_studio_version(ip)` 连接 `ws://<ip>:18333/ws`，发送 `{"cmd":"get_studio_info","id":1}`，从 `id==1` 的 response 读取 `data.version`。依据 `handlers/ws_handler.py:105-157`。
- 删除 `parse_studio_config()` 与配置文件读取路径：实机证明 `xarm_config.json` 的 `xArmStudio.version` 为空串，`release_config.json` 是 2023 年下载清单且 JSON 已损坏。
- 修复握手响应与首帧同段到达导致帧头被吞的 bug（实机报 `0x81` 解码错误），改为带预读缓冲的读取器。
- 帧解析补全：校验 opcode、拼接分片、跳过 ping/pong、识别 close。
- 不引入 `websocket-client` 依赖，用标准库 `socket` 实现。

### 实机验证（192.168.1.76，XI1305 + DG1000）

```text
firmware: 2.8.2
studio  : 2.8.2   （WebSocket）
servo   : 1-6 轴全部 5.0.19
end_io  : 3.1.7
safe    : 5.6.15
pwr     : 5.6.11
```

### 更新文件

- `AGENTS.md`、`CHANGELOG.md`
- `src/xarm_upgrader/devices/dg1000/version_reader.py`
- `tests/unit/test_version_reader.py`（16 例，含实机样本回归）

### 测试

`python scripts/check.py` → `217 passed`，ruff/format/mypy 全部通过。

## v1.21 — 2026-12-03

主题：Phase 1.5 第 4/5 项 —— DG1000 身份与版本读取。

### 变更

- `domain/policies/identity.py` 扩展为完整纯规则层：SN 格式、机型解析（`sn[0]=='X'`、`sn[1]∈{F,I,S}`、代际必须 `1305`）、轴数映射（F=5/I=6/S=7）、SDK 轴数交叉校验、Lite6 控制器判定（`DG`/`DL` + `100`）。
- 明确拒绝旧工具不兼容的 `sn[1]=='X' -> 6` 分支。
- `devices/dg1000/identity.py` 新增 `read_dg1000_identity()`：从适配器读字段 → 组装 `DeviceInfo` → 全量校验；架构必须由外部独立来源传入。
- `devices/dg1000/version_reader.py` 新增 `Dg1000VersionReader`：读固件、逐轴 servo、末端、电源/安全、Studio。`read()` 允许 Studio 失败只记 warning；`read_strict()` 用于复检，任何 warning 抛 `VerificationError`。
- `parse_studio_config()` 只接受已解码字符串，去掉旧项目 `json.loads(encoding=)` 的 3.9+ 报错。
- 电源/安全改为一次 SDK 读取后拆分，避免重复往返。

### 更新文件

- `src/xarm_upgrader/domain/policies/identity.py`
- `src/xarm_upgrader/devices/dg1000/identity.py`、`__init__.py`、`version_reader.py`
- `tests/unit/test_identity.py`（15 例）、`test_dg1000_identity.py`（新增 7 例）、`test_version_reader.py`（新增 12 例）
- `docs/TASKS.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `202 passed`，ruff/format/mypy 全部通过。

### 未验证

未连接真实设备；Studio 配置文件的实际字段、`device_type` 取值、急停状态下的返回码仍需实机确认。XS1305 仍未采样。

## v1.20 — 2026-12-03

主题：新增只读设备版本诊断脚本。

### 变更

- 新增 `scripts/read_device_versions.py`：连接一台控制器，读取固件版本、逐轴关节驱动、末端驱动、电源/安全、SN/轴数/机型，并同时打印解析值与原始返回值。
- 安全边界：只调用只读接口，不使能、不运动、不写参数、不调用 `clean_error()`、不改驱动、不重启；每项独立捕获异常，单项失败不影响其余项。
- `XArmAPI` 显式使用 `enable_report=True` / `report_type='rich'`，因为 `axis`、`device_type` 依赖富上报。
- 退出码：全部成功 `0`，任一项失败 `1`，参数/依赖/连接错误 `2`。
- `devices/sdk/adapter.py` 拆出 `read_servo_version(axis)`，供逐轴报错使用；`read_servo_versions()` 复用该方法。
- README 增加「只读诊断」用法说明。

### 更新文件

- `scripts/read_device_versions.py`（新增）
- `src/xarm_upgrader/devices/sdk/adapter.py`
- `tests/unit/test_read_device_versions_script.py`（新增，5 例）
- `README.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `159 passed`，ruff/format/mypy 全部通过；`--help` 可运行。

### 未验证

脚本未连接真实设备；`axis`/`device_type` 在富上报下的实际可用性、急停状态下的返回码仍需实机确认。

## v1.19 — 2026-12-03

主题：Phase 1.5 第 3 项 —— xArm SDK 只读适配器。

### 变更

- 新增 `devices/sdk/adapter.py`：`XArmSdkAdapter` 把 SDK 原始返回值转换为领域模型，业务层不再接触 tuple/list。
  - 固件版本：`version_number` 三元组 → `Version`；
  - 关节驱动：按 `axis` 逐轴调用 `get_servo_version(i)`，返回有序 `AxisVersion` 元组；
  - 末端：`get_tgpio_version()`；
  - 电源/安全：`get_power_board_version()` 前三位为电源、后三位为安全；
  - 身份：`sn`、`control_box_sn`、`axis`、`device_type` 属性。
- 严格校验：`code != 0`、`*.*.*`、结构异常、非整数、空 SN、非正轴数均抛 `DeviceReadError`；不调用 `clean_error()`，不跳过失败轴，不按 SN 推断轴数。
- `SdkLike` 协议使适配器可用假对象单测，不依赖真实 SDK。

### 更新文件

- `src/xarm_upgrader/devices/sdk/adapter.py`（新增）
- `src/xarm_upgrader/devices/sdk/__init__.py`
- `tests/unit/test_sdk_adapter.py`（新增，13 例）
- `docs/TASKS.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `154 passed`，ruff/format/mypy 全部通过。

### 未验证

未连接真实设备；`version_number` 的运行时取值、急停状态下各接口的 `code`、以及 `get_servo_version` 逐轴调用的实际耗时仍需实机确认。XS1305 实机仍未采样。

## v1.18 — 2026-12-03

主题：Phase 1.5 第 2 项 —— 同步远程命令执行器。

### 变更

- `infrastructure/ssh/command.py` 新增 `SshCommandRunner`，在 `SshTransport` 之上提供同步执行：
  - `run()` 返回完整 `RemoteCommandResult`，非零退出码不抛异常，由上层决定策略；
  - `run_checked()` 非零退出码抛 `RemoteCommandError`，消息只含退出码与截断（400 字符）、脱敏后的 stderr，不含命令原文或凭证；
  - 超时非正值、空白命令在执行前拒绝；不做隐式重试，不拼接脚本，不插入密码。
- `CommandRunner` Protocol 保留，`__init__` 导出 `SshCommandRunner`。
- 注释按新规范使用中文。

### 更新文件

- `src/xarm_upgrader/infrastructure/ssh/command.py`
- `src/xarm_upgrader/infrastructure/ssh/__init__.py`
- `tests/unit/test_ssh_command.py`（新增，8 例）
- `docs/TASKS.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → `140 passed`，ruff/format/mypy 全部通过。

### 未验证

未连接真实控制器；sudo 免密配置、stderr 编码和大输出截断在目标环境的表现待实机确认。

## v1.17 — 2026-12-03

主题：规定代码注释使用中文，并将本次 SSH 移植文件改为中文注释。

### 变更

- `AGENTS.md`「代码要求」新增：代码注释与文档字符串一律使用中文，异常消息、日志键名和机器可读标识符保持英文。
- `docs/DEVELOPMENT.md §2` 同步该规范。
- `infrastructure/ssh/paramiko_transport.py`、`transport.py`、`command.py`、`__init__.py` 及 `tests/unit/test_ssh_transport.py` 的 docstring 与行内注释改为中文；异常消息、协议字段、日志文本保持英文。

### 更新文件

- `AGENTS.md`、`docs/DEVELOPMENT.md`
- `src/xarm_upgrader/infrastructure/ssh/*.py`
- `tests/unit/test_ssh_transport.py`
- `CHANGELOG.md`

### 测试

`python scripts/check.py` → `132 passed`，ruff/format/mypy 全部通过。

## v1.16 — 2026-12-03

主题：Phase 1.5 第 1 项 —— 移植 SSH/SFTP 传输层。

### 变更

- 新增 `infrastructure/ssh/paramiko_transport.py`：`ParamikoSshTransport` 同步实现，paramiko 延迟导入，基础安装不新增依赖。
- 去掉旧项目耦合：无 `GLOBAL`/`report_que`，上传进度改为可选回调；不删除 `~/.ssh/known_hosts`，默认 `RejectPolicy`，可用专用 known_hosts；无硬编码密码。
- 超时：连接、banner、认证、命令、SFTP 通道全部显式设置；命令输出按墙钟 deadline 轮询，超时抛 `RemoteCommandError`，输出上限 64 MB。
- 凭据安全：sudo 使用 `sudo -S -p '' sh -c <shlex.quote>`，密码只写入 stdin，不进入命令字符串、结果对象或日志。
- 传输校验：上传后比对远端 `st_size` 与本地大小；拒绝相对路径、`..` 和 NUL；本地必须是普通文件。
- `SshTransport` 契约新增 `progress_callback` 参数，`__init__` 导出 `ParamikoSshTransport`。

### 更新文件

- `src/xarm_upgrader/infrastructure/ssh/paramiko_transport.py`（新增）
- `src/xarm_upgrader/infrastructure/ssh/transport.py`
- `src/xarm_upgrader/infrastructure/ssh/__init__.py`
- `tests/unit/test_ssh_transport.py`（新增，12 例）
- `docs/TASKS.md`、`CHANGELOG.md`

### 测试

`python scripts/check.py` → ruff、format、mypy、pytest 全部通过，`132 passed`。

### 未验证

未连接真实控制器；host key 策略、sudo 免密/密码交互、大文件上传在目标 DG1000 上的实际行为仍需实机验证。

## v1.15 — 2026-12-03

主题：在项目规则中加入需求澄清流程，接入 `interview-me` skill。

### 变更

- `AGENTS.md` 新增「需求澄清」小节：需求不明确时先调用 `interview-me`，一次一问并附最佳猜测；明确/机械/信息类任务不触发；非交互场景把歧义列为阻塞项。
- 明确该流程从属于第 1-14 条安全约束，不得据此放宽硬件写操作门禁。
- skill 已安装在全局目录 `~/.claude/skills/interview-me`，按需调用，不对每条消息自动执行。

### 更新文件

- `AGENTS.md`：新增需求澄清规则。
- `CHANGELOG.md`：新增本版本。

## v1.14 — 2026-12-03

主题：Phase 1 工程骨架验收完成。

### 验收结果

- `src` layout、`pyproject.toml`、依赖分组和 `scripts/check.py` 均已就位；本地质量门禁覆盖 ruff、ruff format、mypy、pytest。
- Domain 模型、Enum、异常体系和稳定错误码已建立；Domain 层无第三方 I/O 依赖。
- 配置加载与校验、IP 文件解析、预检和资源校验已实现并有单元测试。
- 日志系统包含文件/控制台输出、设备上下文与凭证脱敏，脱敏测试覆盖密码、Token、私钥和 URL 凭证。
- CLI `--help` / `--version` / `--check` 可运行；`BatchManager.run()` 在设备 I/O 前抛出 `NOT_IMPLEMENTED`。
- `python scripts/check.py` 通过：`120 passed`。

### 更新文件

- `docs/TASKS.md`：勾选 Phase 1 全部条目并记录验收证据。
- `CHANGELOG.md`：新增本版本。

## v1.13 — 2026-12-02

主题：初版驱动烧写与失败处理按 `xarm_new_product_tool` 的既有逻辑执行（需求方决定）。

### 决定

- 驱动烧写沿用生产契约：上传/解压 `arm_tool.tar.gz` → 上传 BIN → 调用控制器端 `flash.py` → 解析 `ALL_SUCCEED_FLAG:T`；客户端不部署 `.ko`、不执行 `rmmod`/`insmod`。
- 失败处理与生产一致：停止当前设备，不恢复 `amba-pl011`、不重启被 kill 的服务、不重试、不自动重启；标记 `FAILED`/需人工检查，继续下一台 IP。
- 成功处理与生产一致：所有启用模块完成后整机重启一次，重连复检版本。
- 初版不设置独立 `.ko` 加载验证门禁；维护窗口验证与平台恢复流程继续作为已知风险记录，不阻塞初版开发。
- 保留的新项目安全约束：`flash_retry=0`、每板只调用一次；`ALL_SUCCEED_FLAG:T` 与退出码双判据；重启后复检版本；禁止猜测恢复命令。

### 更新文件

- `docs/DRIVER_FLASH.md`：新增 §9.1 初版行为基线。
- `docs/TASKS.md`：维护窗口 `.ko` 验证和失败恢复两项记录决定，初版不阻塞。
- `docs/MODULES.md §6`：第 12/16 项改为初版按生产逻辑处理。
- `src/xarm_upgrader/upgrades/drivers/flash_tool.py`：补充生产调用序列与失败策略说明。
- `CHANGELOG.md`：新增本版本。

## v1.12 — 2026-12-02

主题：再次核对 `xarm_new_product_tool` 的失败恢复路径，补充“成功路径的板卡复位不等于控制器恢复”的证据。

### 结论

- 生产客户端全文没有 `rmmod` / `insmod` / `modprobe` / `pl011`；唯一 `insmod` 是 x86 init 模板中注释掉的 `xr17v354.ko`。
- 控制器端 `flash.py:85-127` 在烧写前内联 kill 两个进程并切换驱动；成功路径 `flash.py:179-183` 的 `send_reset_for_safe_and_pwr()` 只向安全板/电源板发送复位帧，**不是**控制器驱动或服务恢复。
- 生产项目没有启动 `xArmX3-controler` / `UserProgramServer` 的命令（仅 x86 init 模板 `firmware.py:56` 用 screen 启动），失败后控制器保持“服务已停、官方驱动已载入”状态。
- 客户端 `firmware.py:922-926` 仅在 `all_succeed` 时 `reboot()`，失败返回 `-10`；`reboot()` 无论实际结果都置 `reboot_result=True`，不校验重启是否成功。
- 维护窗口加载验证仍未执行，继续阻塞在平台确认失败恢复流程。

### 更新文件

- `docs/protocol-confirmation.md §4`：补充板卡复位与控制器恢复的区别、无进程启动命令。
- `docs/DRIVER_FLASH.md §9`：同上，并补充 `reboot_result` 无条件为真。
- `CHANGELOG.md`：新增本版本。

## v1.11 — 2026-12-02

主题：复核 `xarm_new_product_tool` 对 `amba-pl011_official.ko` 的加载与失败恢复处理；维护窗口加载验证仍未执行。

### 结论

- **生产客户端不直接处理 `.ko`。** `handlers/tools/firmware.py` 与 `command/robot_test_cmd.py` 全文没有 `rmmod` / `insmod` / `modprobe` / `pl011` 命令；客户端只上传 `arm_tool.tar.gz`、用 `tar -xhvf` 解压、上传 BIN，然后调用控制器端 `flash.py`。`kill_xarmcontroller()` 只杀进程且未被调用。
- **驱动切换是烧写流程的内联步骤。** 控制器端 `flash.py:104-127` 依次 kill `xArmX3-controler` / `UserProgramServer`、`rmmod amba-pl011`、`insmod /lib/modules/<uname -r>/.../amba-pl011_official.ko`、`chmod /dev/ttyAMA1..4`。命令经 `run_cmd()` 的 `os.popen()` 执行，只读 stdout，**不检查返回码**；`is_root=True` 参数未使用，实际依赖外层 `sudo python3`。
- **失败无恢复。** `flash.py` 的 `finally` 只打印 `ALL_SUCCEED_FLAG`，不恢复 `amba-pl011`、不重启被 kill 的服务；`rmmod` 成功后若 `insmod` 失败，流程仍继续。客户端仅在 `all_succeed` 时 `reboot()`，失败返回 `-10`，不重启、不恢复。
- **没有独立加载验证。** 生产项目不存在“先 `insmod` 验证再恢复”的步骤，不能作为维护窗口验证流程复用。维护窗口加载验证仍为待办，必须先由平台确认失败恢复流程。
- 本次仅静态阅读，未执行 `rmmod`/`insmod`、未连接设备、未做任何写操作。

### 更新文件

- `docs/protocol-confirmation.md §8.1`：补充客户端不处理 `.ko`、`run_cmd` 不检查返回码、失败无恢复的精确证据；同步跳过退出码已确认状态。
- `docs/DRIVER_FLASH.md §0`：驱动切换命令与失败恢复行补充客户端侧事实。
- `docs/MODULES.md §6`：第 12/16 项补充生产项目无加载验证/恢复实现。
- `docs/TASKS.md`：维护窗口加载验证与恢复流程两项补充复核记录。
- `CHANGELOG.md`：新增本版本。

## v1.10 — 2026-12-02

主题：客户确认跳过退出码、烧写重试策略和多 IP 失败隔离约定。

### 结论

- **跳过退出码**：正常同版本跳过（模块 `SKIPPED`）和设备 `NO_UPGRADE_REQUIRED` 视为成功，进程退出码 `0`，不重启控制器；不设独立“跳过”退出码，调用方通过结构化结果区分“已升级/无需升级”。失败、阻断、停止或异常跳过返回 `1`；配置/资源错误返回 `2`。
- **烧写重试**：`flash_retry` 固定为 `0`，配置加载器和 `UpgradeContext` 均拒绝非 `0` 值；不移植生产 wrapper 的 5 次调用，也不存在软复位/硬复位重试模式。`retry` 只用于连接、查询和非破坏性操作，不得包裹 Boot/Ymodem/Flash。
- **失败隔离**：单台设备失败只停止该设备，关闭会话并释放设备锁后继续下一台；下一台重新创建会话、重新识别身份并读取版本，不复用失败状态。批次汇总任一台失败时退出码为 `1`，但执行仍继续。操作员 Ctrl+C 为例外，不再启动后续 IP。
- 现有 `ExitCode` 与 `BatchResult` 行为已符合上述约定，本次不改变 CLI 契约；仅补充契约文档、`BatchManager` 类说明和批次汇总回归测试。

### 更新文件

- `docs/UPGRADE_FLOW.md`：§5 失败隔离、§7 退出码改为最终约定。
- `docs/DRIVER_FLASH.md`：§7 重试安全策略改为最终约定。
- `docs/CONFIGURATION.md`：明确 `flash_retry` 只接受 `0`。
- `docs/MODULES.md §6`：新增第 17/18/19 项状态。
- `docs/TASKS.md`：关闭跳过退出码/重试策略与多 IP 隔离两项确认。
- `src/xarm_upgrader/application/batch_manager.py`：补充失败隔离契约说明。
- `tests/unit/test_exit_codes.py`：新增混合批次汇总回归测试。
- `CHANGELOG.md`：新增本版本。

## v1.9 — 2026-12-02

主题：确认末端板 V1.x / 新版 Boot ID 判定依据（代码 + 生产配置），实机 Boot 进入仍未验证。

### 结论

- `joint_update2.py:167` 的实际规则：板号 9 当 `io_version[0] == '1'` 时发 `AA 01`，否则发 `AA 09`；板号 10 为 `AA 0A`，11/12 为 `AA 01`，1-8 为 `AA <板号>`。
- `io_version` 来自 `get_tgpio_version()`（`robot_test_cmd.py:912-919`）。生产自动选包路径同时用 `io_version[0]` 匹配包版本 major（`robot_test_cmd.py:567-582`）。
- 生产配置基线（`config.py:77-80`）证明版本语义：`last_tgpio_version='1.2.0'` 为旧版；`last_end_io_version='2.6.0'`、`last_lite6_end_io_version='3.1.0'`、`last_850_end_io_version='3.1.6'` 为新版。即 1.x → Boot ID 1，2.x/3.x → Boot ID 9。
- 旧代码边界：`'*.*.*'` 会落到 Boot ID 9（危险）；`10.x` 因首字符判断会被误判为 1；`None`/空串抛异常导致单板失败。新项目应解析 major：1→1、2/3→9、其余阻断。
- 实机 Boot 进入行为仍未验证：`192.168.1.76` 当前为 XS1303、急停 IO 触发（err=2），`get_tgpio_version()` 返回 `(10, '*.*.*')`；未执行 Boot、串口、烧写或驱动切换。

### 更新文件

- `docs/protocol-confirmation.md`：§5.2 增加判定依据确认、代码边界表、实机验证前置条件。
- `docs/DRIVER_FLASH.md`：§0 Boot ID 行、§4 兼容规则、§6 待确认项同步。
- `docs/MODULES.md §6`：第 9 项状态与边界说明更新。
- `docs/TASKS.md`：拆分“代码依据确认”已完成、“实机 Boot 进入”待验证。
- `CHANGELOG.md`：新增本版本。

## v1.8 — 2026-12-02

主题：向需求方回写两处版本读取接口修正，附生产代码、SDK 与实机证据。

### 结论

- **Firmware**：需求写法 `get_version()` 返回 `(code, "axis,type,sn,control_box_sn,vX.Y.Z")` 复合串，不能作为版本号；生产代码使用 `'.'.join(map(str, xarm.version_number))`（`robot_test_cmd.py:215-216`）。修正为读取 `xarm.version_number` 三元组。
- **Safe/PWR**：`get_tgpio_version()` 是 End IO（tool GPIO）版本，不包含安全/电源版本；生产代码使用 `arm.get_power_board_version()`，前 3 位为电源、后 3 位为安全（`robot_test_cmd.py:432,449,482`）。实机 `(0, [5,6,11,5,6,15])` → 电源 `5.6.11`、安全 `5.6.15`。
- End IO 读取方式不变，仍用 `get_tgpio_version()`。
- 新增验收用例：复合串不得当版本号；`version_number=(0,0,0)` 阻断；电源/安全 `ret != 0`、长度不足 6、非整数均阻断；`'*.*.*'` 无效。
- 回写文档状态为“待需求方确认”，未对外发送。

### 更新文件

- `docs/REQUIREMENTS_CORRECTIONS.md`：新增需求回写文档（结论表、两处修正、实现约束、验收用例、证据索引、待确认清单）。
- `docs/MODULES.md`：§2 Firmware/Safe 说明改为指向回写文档；§6 第 1 项状态更新。
- `docs/TASKS.md`：回写项标记完成，注明待需求方确认。
- `docs/REUSE_MAP.md`：§3 要点补充回写文档指针。
- `README.md`：文档索引新增需求回写。
- `CHANGELOG.md`：新增本版本。

## v1.7 — 2026-12-02

主题：确认 `XF1305 / XI1305 / XS1305` 轴数映射（SDK 源码 + 实机一致性）。

### 结论

- SDK `1.18.11` `xarm/x3/xarm.py:1840` 明确定义 `axis_map = {5: 'F', 6: 'I', 7: 'S'}`；`:1844` 要求标准 xArm SN 满足 `sn[0] == 'X' and sn[1] == axis_map[self.axis]`。
- 映射结论：`XF1305` → 5 轴，`XI1305` → 6 轴，`XS1305` → 7 轴。`1305` 是系列/代际代号，不是轴数。
- 2026-12-02 实机 `XS130308B22L06`（`XS` 前缀）报告 `xarm.axis=7`，与 `S → 7` 一致。
- 运行时轴数以 SDK `xarm.axis` 为准（`base.py:477-481` 从控制器版本串第一段解析）；SN 前缀映射只作交叉校验，不一致必须阻断。
- 旧代码 `robot_test_cmd.py:276` 的 `sn[1] == 'X' → 6` 分支 SDK 不支持，**不得移植**。
- XS1305 实机仍未采样：本次只关闭映射规则，不关闭 XS1305 机型验收；`device_type`、关节/末端版本、Boot ID 仍待真正 XS1305、急停释放、授权使能后读取。

### 更新文件

- `docs/protocol-confirmation.md`：新增 §8.5；更新 §9/§10。
- `docs/TASKS.md`：轴数映射项标记完成，保留 XS1305 实机采样待办。
- `docs/MODULES.md §6`：第 8 项改为“已核实（SDK 源码）”。
- `docs/REUSE_MAP.md`：§4 补充 SDK 映射依据与 `X` 分支禁移植说明。
- `src/xarm_upgrader/domain/policies/identity.py`、`domain/enums/device.py`：更新过时的 Phase 0 注释。
- `CHANGELOG.md`：新增本版本。

## v1.6 — 2026-12-02

主题：DG1000 SDK 只读实机采样（目标组合写的是 XS1305，实机为 XS1303）。

### 结论

- 实机完整 SN：`XS130308B22L06`，前缀 **`XS1303`，不是 `XS1305`**；`control_box_sn` 完整值 `DG100022050L01`。
- `xarm.sn` / `xarm.control_box_sn` 在调用 `get_robot_sn()` 前返回短型号 `XS1303` / `DG1000`，调用后才变为完整 SN；身份读取必须用 `get_robot_sn()` 或其后属性。
- `version_number=(2,7,110)`、`axis=7`、`device_type=7`、`state=4`；`get_err_warn_code()` 为 `(0,[2,0])`，错误码 2 = 急停 IO 触发。
- 急停状态下 7 个关节 `status=3`，`get_servo_version(8)` 返回 `(10, ['*.*.*'×7])`、`get_tgpio_version()` 返回 `(10,'*.*.*')`；这些是无效值，不能用于 Boot ID 或包选择。
- `get_power_board_version()` 返回 `(0,[5,6,11,5,6,15])`；按生产口径电源 `5.6.11`、安全 `5.6.15`。
- 18330 发送 `UFACTORY` 返回 128 bytes 非空，符合生产 `is_new_password()` 判定；未解密、未使用凭证。
- `uname -m=aarch64` 沿用 §8.2 同机只读结果，本次未重复执行。

### 仍开放

- XS1305 未实机验证：本次设备是 XS1303，且急停触发、关节未使能；需在真正的 XS1305、急停释放、授权使能后重采关节/末端版本。
- 新项目身份校验必须使用 14 位完整 SN；`xarm.sn` 初始短型号值会造成误判。

### 更新文件

- `docs/protocol-confirmation.md`：新增 §8.4；更新 §9/§10。
- `docs/TASKS.md`：采样项标记为部分完成，保留 XS1305 复采待办。
- `docs/MODULES.md §6`：第 2、7、8 项补充实测与 `*.*.*` 语义。
- `CHANGELOG.md`：新增本版本。

## v1.5 — 2026-12-02

主题：核对生产现场 `arm_tool.tar.gz` 与本仓库样本 SHA256。

### 结论

- 本仓库样本：`tools/arm_tool.tar.gz`，28,230 bytes，SHA256 `4ff286cfb0a134a9018bed9cf2917accd4988a3110e29f1e5a9c7d9e74e709dc`。
- 生产资源目录：`\\192.168.1.19\releases\QA_Data\resources\tools\driver_update\arm_tool.tar.gz`，同大小、同 SHA256。
- 生产分发包：`\\192.168.1.19\releases\QA_Data\resources.zip` 内 `resources/tools/driver_update/arm_tool.tar.gz` 条目，同大小、同 SHA256。
- 已安装生产工具：`C:\Program Files\UFACTORY 生产工具\resources\tools\driver_update\arm_tool.tar.gz`，同大小、同 SHA256。
- 本机生产工具构建资源 `D:\rust\xarm-tool\src-tauri\target\debug\resources\tools\driver_update\arm_tool.tar.gz` 也同哈希，作为旁证。
- **结论：生产 tar 与本仓库样本字节一致，未发现漂移；对 `flash.py` 的静态分析继续适用于生产 tar。**
- 限制：未直接读取控制器上已解压的 `/home/uf/joint_lite6_flash_tool/flash.py`；生产流程解压后会删除上传的 tar。如需确认现场副本未改动，可在维护窗口对 `flash.py` 计算 SHA256，与 `5288ca47...` 比较。

### 更新文件

- `docs/protocol-confirmation.md`：§8.1 更新生产 tar 行；新增 §8.3 哈希核对表；更新 §9/§10。
- `docs/TASKS.md`：关闭生产 tar 哈希待办，记录证据。
- `docs/DRIVER_FLASH.md`：新增生产 tar 哈希行，更新参数 3/4 状态。
- `docs/REUSE_MAP.md`：§7.1/§12 同步。
- `CHANGELOG.md`：新增本版本。

## v1.4 — 2026-12-02

主题：DG1000 `.ko` 预置实机只读确认。

### 结论

- DG1000 实机：`uname -m=aarch64`、`uname -r=5.10.110-rt65-v8-v1.0.2+`、Debian 11。
- 目标路径 `/lib/modules/5.10.110-rt65-v8-v1.0.2+/kernel/drivers/tty/serial/amba-pl011_official.ko` **存在**，44,000 bytes，SHA256 `dad86ba2b8010f505abcbeddf3eef393605ddf45cc6a855db6dc29e3db46b5f4`，`vermagic` 与 `uname -r` 完全一致。
- 归档内 `.ko` 面向 `5.10.92-rt60-v8-v1.0.1+`，SHA256 `841566a2...`，**不可部署到该 DG1000**。生产工具依赖镜像预置，不能从归档复制。
- 检查时 `lsmod` 显示标准 `amba_pl011` 已加载，`amba_pl011_official` 未加载；未执行 `rmmod`/`insmod`，加载仍未验证。
- `flash.py` 只检查文件存在、不校验 `vermagic`，且不检查 `insmod` 返回码；新项目预检必须校验路径、模块名、架构和 `vermagic`。

### 更新文件

- `docs/protocol-confirmation.md`：新增 §8.2 实机只读记录，更新状态和下一步。
- `docs/TASKS.md`：关闭 `.ko` 预置阻塞，新增加载验证待办；记录归档 `.ko` 不兼容。
- `docs/DRIVER_FLASH.md`：更新 `.ko` 部署/兼容性/加载验证说明。
- `docs/MODULES.md §6`：更新第 11 项，新增第 16 项加载验证。
- `docs/REUSE_MAP.md`：§7.1/§12 同步。

## v1.3 — 2026-12-02

主题：从生产项目 `xarm_new_product_tool` 复核 Phase 0 新增阻塞项（仅静态代码阅读，未连接设备）。

### 结论

- **`.ko` 部署**：生产 `decompression_flash_tool()` 只解压，不复制归档内 `drivers/amba-pl011_official.ko`；`flash.py` 只读 `/lib/modules/$(uname -r)/...`。生产能烧写只能说明镜像已预置，仍需实机 `test -f` 确认。
- **失败恢复**：生产 `flash_joint_lite6_firmware` 仅在全部成功时 `reboot()`，失败返回 `-10`；`flash.py` 不恢复驱动/服务。生产项目没有可复用恢复实现。
- **超时**：`flash.py` 串口无读超时；生产 `SSHTransport.exec_command()` 也无默认超时，`stdout.readlines()` 可无限等待。
- **`io_version`**：SDK 读取失败通常返回 `'*.*.*'` 而非空串；生产自动选包路径检查 `io_ret`，烧写调用却忽略 `io_ret`。
- **板号 8**：现行生产工具已删除 `ft_bin_file` 和上传分支，`range(1, 8)` 只处理 1-7；FT 不在当前范围。
- **tar 哈希**：生产项目不含 `resources/tools/driver_update/arm_tool.tar.gz`，无法离线核对。
- **跳过/重试**：生产没有跳过状态或跳过退出码；全部模块未勾选时仍会 `reboot()`；5 次重试实际是 5 次相同调用。

### 更新文件

- `docs/protocol-confirmation.md`：新增 §8.1 复核表，修正 `io_version`、板号 8、失败恢复和下一步。
- `docs/TASKS.md`：标记复核完成，补充 `.ko`、恢复、板号 8、`io_version`、tar 哈希和跳过/重试结论。
- `docs/DRIVER_FLASH.md`：§0/§3/§7/§9 补生产项目证据。
- `docs/MODULES.md §6`：新增板号 8、`io_version`、全未选重启三项状态。
- `docs/REUSE_MAP.md`：§7.1/§12 补生产复核结论。

## v1.2 — 2026-12-02

主题：Phase 0 第一项完成——静态通读 `tools/arm_tool.tar.gz` 内的 `flash.py`、`joint_update2.py` 和 `ymodem.py`（未连接设备、未执行烧写）。

### 新增

- `docs/protocol-confirmation.md`：归档哈希、调用契约、ARM 串口节点、`amba-pl011` 切换命令、复位帧/Boot ID、YMODEM 参数、`ALL_SUCCEED_FLAG` 输出条件、缺陷与剩余阻塞项。

### 修正

- ARM 串口节点已回填：9→`ttyAMA2`、10→`ttyAMA3`、11→`ttyAMA4`、其余（1-8、12）→`ttyAMA1`；构造参数 `ttyAMA4` 未用于单板路径。
- Boot ID 已按实际代码回填：1-8 用 `AA <id>`；9 视 `io_version[0]` 用 1 或 9；10 用 `AA 0A`；11/12 用 `AA 01`。
- `flash.py` 第 3/4 参数（软/硬复位、次数）在单板路径中未使用；生产 wrapper 的 5 次重试实际相同。
- 记录新的阻塞项：`amba-pl011_official.ko` 的部署路径未在归档中处理；失败后不恢复驱动/服务；串口无读超时。

### 其他

- `TASKS.md`、`MODULES.md §6`、`DRIVER_FLASH.md §0/§3/§4/§6/§7/§9`、`REUSE_MAP.md §7.2/§8/§12` 同步回写。

## v1.1 — 2026-12-02

主题：把 `xarm_new_product_tool` 中可复用的逻辑映射进规范，并用已核实的代码事实关闭大部分"待确认事项"。

### 新增

- `docs/REUSE_MAP.md`：新项目模块 → 旧项目源码（含行号）→ 复用方式 → 必修缺陷；SSH / SDK / 身份 / 固件 / Studio / 驱动烧写 / 串口协议参考 / 版本比较 / 重启 / 配置日志；移植检查清单。
- `docs/DRIVER_FLASH.md §0`：已核实的协议与调用事实表（`flash.py` 调用契约、CRC16-Modbus 软复位帧、CCITT-0 Ymodem-1K、Boot 时序、板号、远端文件名），标注确认级别。
- `docs/TASKS.md Phase 1.5`：移植任务与验收标准。
- `AGENTS.md` 规则 15-19：旧项目复用约束。

### 修正

- DG1000 在现有工具中识别为 **ARM（aarch64）** Lite6 系列控制器，初版只需实现 ARM 路径（`REUSE_MAP §0`、`ARCHITECTURE §10`）。
- 固件版本读取：`xarm.version_number` 属性，而非需求文档的 `get_version()`（`MODULES §2`）。
- 安全 / 电源版本来源：`xarm.arm.get_power_board_version()` 前三 / 后三位，而非 `get_tgpio_version()` 切片（`MODULES §2`）。
- 串口 / Boot / YMODEM 实现不在仓库中，位于缺失的 `arm_tool.tar.gz` 内 `flash.py`；初版推荐沿用"客户端编排 + 控制器端执行"（`DRIVER_FLASH §0`）。
- 旧 x86 实现的串口节点（`ttyXR0/1/3`）与需求附录 C（`ttyXR4~7`）不一致，待以 `flash.py` 回填（`DRIVER_FLASH §3`）。
- 旧代码对末端板及以后统一用引导 ID 1，与需求"新版为 9"冲突（`DRIVER_FLASH §0`、`MODULES §6`）。

### 其他

- `ARCHITECTURE.md`：补充重启等待/重连策略、备份清理时机、§10 与旧项目的关系与硬约束。
- `MODULES.md §6`：由"未确认事项"改为带状态的事项表（10 项：6 已核实、4 待实机/待确认）。
- `README.md`：规范版本号、代码来源说明、文档索引加入复用地图。

## v1.0 — 2026-12-02

初始规范：README、AGENTS、ARCHITECTURE、MODULES、UPGRADE_FLOW、DRIVER_FLASH、CONFIGURATION、DEVELOPMENT、TESTING、TASKS。
