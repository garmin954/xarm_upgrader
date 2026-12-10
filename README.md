# xarm-batch-upgrader

面向 xArm 控制器与驱动板的批量升级工具。初版采用同步、逐台、逐模块串行执行方式，提供 CLI 与 Python API。

规范版本：**v1.1**（2026-12-02）。相对 v1.0 的变化见 [CHANGELOG](CHANGELOG.md)。

## 代码来源

设备端操作逻辑（SSH 传输、固件/Studio 安装脚本、烧写工具调用、版本读取）移植自内部生产工具 `xarm_new_product_tool`。逐模块映射、源码行号、已知缺陷与移植检查清单见 [复用地图](docs/REUSE_MAP.md)。**不移植**其 tornado 框架、`GLOBAL` 单例、任何硬编码凭据。

## 正式支持范围

- 正式支持组合：XF1305 / XI1305 / XS1305 机械臂 + DG1000 Mini 通用控制器（2026-12-10 客户确认）。
- 三种机型同属 1305 代际，仅轴数不同：XF1305=5 轴、XI1305=6 轴、XS1305=7 轴。
- 更早代际（XS1303、UF850 等）或未列入支持矩阵的机型仍不得宣称支持；新增机型须完成真机测试并通过客户验收。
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
```

`--ip` 与 `--ip-file` 同时提供时，以 `--ip` 为准。默认 IP 文件为 `ips.txt`。

真实固件/Studio/驱动包放在 `packages/`，生产烧写工具归档放在 `tools/`；两者不纳入版本库（体积大且为厂商制品），请按 [配置规范](docs/CONFIGURATION.md) 在本地放置；`--check` 会报告缺失路径。

## 只读诊断

升级前可用诊断脚本读取一台控制器的身份与版本，用于核对 SDK 返回结构：

```bash
python scripts/read_device_versions.py --ip 192.168.1.76
python scripts/read_device_versions.py --ip 192.168.1.76 --json
```

脚本只调用只读接口：不使能、不运动、不写参数、不调用 `clean_error()`、不改驱动、不重启控制器。每项独立捕获异常，单项失败不影响其余项；全部成功退出码 `0`，任一项失败 `1`，参数或依赖错误 `2`。

控制器未使能或处于急停 IO 错误时，生产预检默认会因 servo/end_io 版本不可读而阻断。确需在未使能状态预检时，可显式开启受控 CO0：配置 `common.preflight_co0 = true`，或 CLI 加 `--allow-preflight-co0`。该路径只切换 CO0 可逆数字输出，读取身份/版本后恢复原值，**不使能、不运动**；默认关闭，详见 [配置规范](docs/CONFIGURATION.md) 与 [升级流程 §9](docs/UPGRADE_FLOW.md)。

## 文档索引

- [架构设计](docs/ARCHITECTURE.md)
- [项目结构与流程总图](docs/PROJECT_MAP.md)
- [复用地图（旧项目 → 新项目）](docs/REUSE_MAP.md)
- [开发规范](docs/DEVELOPMENT.md)
- [模块接口](docs/MODULES.md)
- [需求回写：版本读取接口修正](docs/REQUIREMENTS_CORRECTIONS.md)
- [升级流程与状态机](docs/UPGRADE_FLOW.md)
- [驱动烧写协议](docs/DRIVER_FLASH.md)
- [配置与升级包规范](docs/CONFIGURATION.md)
- [测试与验收](docs/TESTING.md)
- [开发任务拆分](docs/TASKS.md)
- [AI Agent 规则](AGENTS.md)
- [变更记录](CHANGELOG.md)

## 重要限制

本文档中的串口私有协议、Boot 时序、CRC16 参数、Ymodem 细节及 SDK 版本返回结构，必须以硬件团队提供的正式协议资料、现有可运行工具和实机抓包结果为准。未验证的字段不得由开发者或 AI Agent 猜测实现。

v1.1 已从现有工具代码核实的事实（CRC16 算法、YMODEM 变体、`flash.py` 调用契约、版本读取 API）汇总在 `docs/DRIVER_FLASH.md §0` 与 `docs/MODULES.md §6`，标注为"待实机"的项仍不得视为已验证。
