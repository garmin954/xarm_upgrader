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

定义统一异常基类 `UpgradeError`，至少区分：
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
- `UpgradeCancelled`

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

## 8. 工程质量门禁

提交前执行：

```bash
ruff check .
ruff format --check .
mypy src/
pytest -q
```

所有新增功能必须有单元测试；涉及 SSH、升级脚本、串口协议的功能必须有集成测试或可重复的协议模拟测试。
