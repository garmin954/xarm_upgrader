# CHANGELOG

<!-- version list -->

## v1.2.1 (2026-12-23)

### Refactoring

- **studio**: 移除 release_config.json 读写逻辑
  ([`a07c6cd`](https://github.com/garmin954/xarm_upgrader/commit/a07c6cdc14a41447b0f18c86541a5b2aeec5a76f))


## v1.2.0 (2026-12-22)

### Testing

- 移除测试对本地忽略配置文件的依赖
  ([`ae31042`](https://github.com/garmin954/xarm_upgrader/commit/ae310421cff48b74e72e451b5c787425dd1d5595))


## v1.1.0 (2026-12-22)

### Chores

- **python**: 将支持范围调整为 3.11–3.14
  ([`5021dbe`](https://github.com/garmin954/xarm_upgrader/commit/5021dbe48202b1b1c59121cec23902e6df40ce61))

### Continuous Integration

- **release**: 发布后上传构建产物到 GitHub Release
  ([`744b325`](https://github.com/garmin954/xarm_upgrader/commit/744b3255744a1ecb925986f38232020b46a3110c))

### Documentation

- 修正版本读取错误的排查指引
  ([`e8f8719`](https://github.com/garmin954/xarm_upgrader/commit/e8f8719d1377c2bf81da35cf8e32ac5c290c8563))

- **architecture**: 使用 Mermaid 渲染分层结构
  ([`23b6b3c`](https://github.com/garmin954/xarm_upgrader/commit/23b6b3c982294de17c95310cd2b26d5af9c309f7))

- **pages**: 新增 MkDocs Material 文档站
  ([`67430a7`](https://github.com/garmin954/xarm_upgrader/commit/67430a74008e82e89dc3a22aef5a1342d31710c4))

### Features

- **studio**: 安装后立即重启校验并发起跳过重启选项
  ([`712ebfc`](https://github.com/garmin954/xarm_upgrader/commit/712ebfc56b818f816dd0c749a80b79ef85ab445e))

- **studio**: 新增 Studio 服务重启能力与联调脚本
  ([`27ac0c2`](https://github.com/garmin954/xarm_upgrader/commit/27ac0c24ccf579a3da418448459bfad5de3182d7))


## v1.0.0 (2026-12-16)

### Bug Fixes

- **ssh**: 正式连接默认接受未知主机密钥
  ([`fd7ab14`](https://github.com/garmin954/xarm_upgrader/commit/fd7ab1460f6c37e69d1605c5b724ef4ad3d32b33))

- **身份**: 严格校验控制器 SN 必须为 DG1000 前缀
  ([`bfd9c69`](https://github.com/garmin954/xarm_upgrader/commit/bfd9c691bbfdf8cf1467f4c8e6e8ed64442eccc4))

### Chores

- **release**: 包版本改为单一来源
  ([`75d0de9`](https://github.com/garmin954/xarm_upgrader/commit/75d0de9d7d6fcf0f5c9f0aed77d8445cad0f0e79))

- **release**: 接入语义化自动发布流程
  ([`421fb38`](https://github.com/garmin954/xarm_upgrader/commit/421fb38762cd662a5efea4dea9833b941837b084))

- **清理**: 删除死代码、空包与重复制品
  ([`0efdb91`](https://github.com/garmin954/xarm_upgrader/commit/0efdb9134b6538f914507397e6db116f677768c3))

- **配置**: 新增 Servo 与 End IO 临时恢复配置
  ([`96d2c5b`](https://github.com/garmin954/xarm_upgrader/commit/96d2c5b24bcbc230214713cd348b764d13601f6d))

- **配置**: 测试脚本 INI 配置集中到 configs 目录
  ([`2418ecc`](https://github.com/garmin954/xarm_upgrader/commit/2418eccfa1b7d099ef517b7b34736cc924bea7ff))

### Continuous Integration

- **release**: 新增语义化发布流程并统一版本来源
  ([`eb4cfdc`](https://github.com/garmin954/xarm_upgrader/commit/eb4cfdcf6f8123dcc6afaae3e480244aa3d9440d))

- **release**: 测试任务安装 device 依赖以匹配类型检查环境
  ([`5803457`](https://github.com/garmin954/xarm_upgrader/commit/580345796560fbe9c33d683592ca23760b97fc5b))

### Documentation

- 新增 PROJECT_MAP 项目结构与流程总图
  ([`dd3bf16`](https://github.com/garmin954/xarm_upgrader/commit/dd3bf165f6ef3ff1199225c837d3e949063e8c0d))

- 统一 CLI 入口与 SDK 安装说明
  ([`fbd3dec`](https://github.com/garmin954/xarm_upgrader/commit/fbd3dec2ba73f042a911ef0d477a110a2ca77250))

- **agents**: 新增需求澄清流程规则
  ([`51c47c2`](https://github.com/garmin954/xarm_upgrader/commit/51c47c28adee34ca672032cd19405e4e1f6017c6))

- **studio**: 更正版本来源为 WS get_studio_info
  ([`0efdb91`](https://github.com/garmin954/xarm_upgrader/commit/0efdb9134b6538f914507397e6db116f677768c3))

- **架构**: 新增架构蓝图并精简冗余文档字符串
  ([`80746ed`](https://github.com/garmin954/xarm_upgrader/commit/80746ed51dc355f1edb850bca785b9069855ce2e))

- **硬件测试**: 记录 XS1305 只读联调结果
  ([`84e6926`](https://github.com/garmin954/xarm_upgrader/commit/84e6926c6783154b2ace1d309fb63863f1d59d15))

- **蓝图**: 新增六类模块执行蓝图与HTML预览
  ([`947c46a`](https://github.com/garmin954/xarm_upgrader/commit/947c46a94a0087fa0bddaee8f47af85dcf460f02))

### Features

- 同步更新 README、文档与测试。
  ([`1b739e9`](https://github.com/garmin954/xarm_upgrader/commit/1b739e9978285065b7dea9a5572db5cac1f84776))

- 新增只读探测脚本 `hardware_tgpio_version_probe.py`。
  ([`1f4cadd`](https://github.com/garmin954/xarm_upgrader/commit/1f4caddd6b3ee6db417cab7d9782f53b123cc329))

- **API**: 新增 XarmUpgrader 门面类并取代函数式 API
  ([`9caebca`](https://github.com/garmin954/xarm_upgrader/commit/9caebca1068842412c44a2b9211cb46267046eb6))

- **API**: 新增函数式 run_upgrade 与结果字典投影
  ([`6272b96`](https://github.com/garmin954/xarm_upgrader/commit/6272b96d6710bb2a7b0103a91da9dcb30ae94de6))

- **flash**: 驱动烧写按 common.retry 重试
  ([`d5b41b7`](https://github.com/garmin954/xarm_upgrader/commit/d5b41b7c6e34705ad18aebe152747152289e3d2b))

- **package**: 包校验收敛为统一模块
  ([`672abb7`](https://github.com/garmin954/xarm_upgrader/commit/672abb7221f109003541548110f40bb1168e4c38))

- **SDK**: 支持作为 Python SDK 导入使用
  ([`46d7b03`](https://github.com/garmin954/xarm_upgrader/commit/46d7b03d679fa68ae2183d99d04983f51c55d0fb))

- **SDK适配**: 读取版本失败时提示断开机械臂使能
  ([`1ed7faa`](https://github.com/garmin954/xarm_upgrader/commit/1ed7faaecc973ad352354b69fd4b6a76016030ca))

- **ssh**: 实现基于 Paramiko 的 SSH/SFTP 传输
  ([`0ace070`](https://github.com/garmin954/xarm_upgrader/commit/0ace0700c62aebde06a9504ed0e2bf1501317f61))

- **SSH**: 密码改为固定值并新增真机只读联调
  ([`e658a06`](https://github.com/garmin954/xarm_upgrader/commit/e658a067dd9c6e90dd2eac9fc811585b29e4f829))

- **ssh**: 新增同步远程命令执行器
  ([`eebc538`](https://github.com/garmin954/xarm_upgrader/commit/eebc538c0794a683b9f02ddce825e8322ec1ffa7))

- **ssh**: 统一注释中文并定义传输契约
  ([`726645f`](https://github.com/garmin954/xarm_upgrader/commit/726645fba5ad61cf7e0d8d036d71d74769e00505))

- **Studio**: 残留备份不再阻断安装
  ([`30a9608`](https://github.com/garmin954/xarm_upgrader/commit/30a9608481ef6465a4ff530d3be205358daae264))

- **Studio**: 移植Studio离线安装器并修复旧项目缺陷
  ([`5c02ce6`](https://github.com/garmin954/xarm_upgrader/commit/5c02ce643aeb1046e78b2ddf1b0b966ef36ac7af))

- **升级器**: 统一接口接线 Firmware 与 Studio
  ([`7e7fddd`](https://github.com/garmin954/xarm_upgrader/commit/7e7fddd5b0cb3ac473a50d285d0019d10d7fb40c))

- **取消**: Ctrl+C 立即输出等待提示
  ([`3396d67`](https://github.com/garmin954/xarm_upgrader/commit/3396d67e77308b326e607baa220afae6bb38f3b5))

- **固件**: 新增安装脚本离线预演与dry-run开关
  ([`0262ef2`](https://github.com/garmin954/xarm_upgrader/commit/0262ef25e1161db31640b3ac2b1898521088660d))

- **复检**: 接入 CO0 临时置高读取 servo/end_io 版本
  ([`1dd455a`](https://github.com/garmin954/xarm_upgrader/commit/1dd455a4c025a4a9e4a28e0d0221afd31e5bdc20))

- **复检**: 新增 H11 生产 run_upgrade 端到端复检探针
  ([`dd3bf16`](https://github.com/garmin954/xarm_upgrader/commit/dd3bf165f6ef3ff1199225c837d3e949063e8c0d))

- **恢复**: 新增临时假设版本恢复脚本
  ([`96d2c5b`](https://github.com/garmin954/xarm_upgrader/commit/96d2c5b24bcbc230214713cd348b764d13601f6d))

- **支持矩阵**: 正式支持 XF1305、XI1305、XS1305
  ([`f762232`](https://github.com/garmin954/xarm_upgrader/commit/f7622322573432da30b3f2db3a2eec1cf31c75d5))

- **日志**: 拆分批次汇总与设备明细日志
  ([`b55ac2b`](https://github.com/garmin954/xarm_upgrader/commit/b55ac2bc31a55099ddd63ad3681be1e0c1cc9e9b))

- **日志**: 改用显式句柄管理日志生命周期
  ([`6b28bef`](https://github.com/garmin954/xarm_upgrader/commit/6b28bef8338627e49c3c584f39a3e2a8ab1823da))

- **日志**: 新增控制台逐步进度日志
  ([`df29cd3`](https://github.com/garmin954/xarm_upgrader/commit/df29cd320daa2b04fcec6979485b5585c6e99dfb))

- **日志**: 统一失败日志为阶段WARNING加设备级单条ERROR
  ([`256075a`](https://github.com/garmin954/xarm_upgrader/commit/256075a37fe89650edd029eca779bf17280dcd4a))

- **日志**: 记录设备端脚本输出尾部
  ([`4149a7a`](https://github.com/garmin954/xarm_upgrader/commit/4149a7afa2d8a503bc820875c3466983e650d9da))

- **架构**: 统一失败与取消到设备状态的映射
  ([`e691b88`](https://github.com/garmin954/xarm_upgrader/commit/e691b882276ceb2745d3f65a5e7c4548b523b283))

- **测试**: 新增旧项目缺陷静态回归守卫
  ([`6e27869`](https://github.com/garmin954/xarm_upgrader/commit/6e278694a070b1e977968ac9a85a5146696cb644))

- **版本**: Studio版本改为WebSocket读取
  ([`1eda5a5`](https://github.com/garmin954/xarm_upgrader/commit/1eda5a547c805061ed43bfc55a00b45dc509e78a))

- **版本**: 实现DG1000六类版本读取与Studio解析
  ([`1e0d578`](https://github.com/garmin954/xarm_upgrader/commit/1e0d57819759b3eff50d7cc9be6c99a373ce6c96))

- **版本读取**: 按启用模块收窄版本读取范围
  ([`a87c7b7`](https://github.com/garmin954/xarm_upgrader/commit/a87c7b712e71774e6ac94d20f0ede9e8decb9509))

- **版本读取**: 新增当前版本与配置读写 API
  ([`0897c7b`](https://github.com/garmin954/xarm_upgrader/commit/0897c7bd602ebb1f9fcf762c17c4de97fc44885c))

- **结果**: 结果新增 xarm_type 并回填预检身份
  ([`12660ae`](https://github.com/garmin954/xarm_upgrader/commit/12660aec3deaaa9a779da95dd328845105707938))

- **结果**: 预检失败时仍显示配置模块清单
  ([`eceb2bb`](https://github.com/garmin954/xarm_upgrader/commit/eceb2bb3508f9b7129f7cb5e1e2e63cb7f914d7c))

- **结果契约**: 新增公开 SDK 结果模块并重新导出
  ([`885b8ce`](https://github.com/garmin954/xarm_upgrader/commit/885b8ce77f0df10b8e8454b8ab5519431b2aea9f))

- **编排**: 实现单设备生命周期与批次串行
  ([`835ec9c`](https://github.com/garmin954/xarm_upgrader/commit/835ec9c9a9fee024a8cf1649d29b62b7d9e48d74))

- **编排**: 实现固定顺序模块执行器
  ([`2f0ff7b`](https://github.com/garmin954/xarm_upgrader/commit/2f0ff7b220bc374d1ddf3763d7933a8047c92930))

- **脚本**: 新增 H12 全部跳过路径真机联调脚本
  ([`d068d0c`](https://github.com/garmin954/xarm_upgrader/commit/d068d0c62aabc869795839d8b41e0ed4b53e62a0))

- **脚本**: 新增 H18 Servo 单轴与全轴烧写联调脚本
  ([`49a877f`](https://github.com/garmin954/xarm_upgrader/commit/49a877ff4d8d98a9c7b1aa9e84fe2cf79fa90f10))

- **脚本**: 新增 H19 End IO 烧写联调脚本
  ([`33e5dfc`](https://github.com/garmin954/xarm_upgrader/commit/33e5dfc6b7153ae47d07c5aeeaba878974100413))

- **脚本**: 新增 H6 设备锁真机联调脚本
  ([`03f8739`](https://github.com/garmin954/xarm_upgrader/commit/03f873951a2ad814bba43775329b062108e38d47))

- **脚本**: 新增 H7 固件安装真机联调脚本
  ([`b764b1b`](https://github.com/garmin954/xarm_upgrader/commit/b764b1be8e12183e511a907406c6beb3e56ad55d))

- **脚本**: 新增 H8 Studio 失败回滚真机联调脚本
  ([`e9b224e`](https://github.com/garmin954/xarm_upgrader/commit/e9b224e18341b3f2a15d8fc0855bc76845e9c902))

- **脚本**: 新增 H8 Studio 安装真机联调脚本
  ([`07a42dc`](https://github.com/garmin954/xarm_upgrader/commit/07a42dc88d2207358ab4492b1c4087e0d8a78f09))

- **脚本**: 新增 SAFE 应急恢复烧写脚本
  ([`31182f8`](https://github.com/garmin954/xarm_upgrader/commit/31182f8394c04efd25fd11110f91e898b28e11d2))

- **脚本**: 新增 Safe/PWR 烧写与 PWR 应急恢复脚本
  ([`c8a7a0a`](https://github.com/garmin954/xarm_upgrader/commit/c8a7a0a0daf563744d87577f6c689e5b099ee1d4))

- **脚本**: 硬件脚本新增预检 CO0 辅助参数
  ([`96d2c5b`](https://github.com/garmin954/xarm_upgrader/commit/96d2c5b24bcbc230214713cd348b764d13601f6d))

- **解锁**: 新增 --unlock 卸载残留设备锁命令
  ([`6cbf829`](https://github.com/garmin954/xarm_upgrader/commit/6cbf8291bc8ff7802d10e9edc37e091bd2082c5a))

- **设备**: 新增 DG1000 真实会话与设备工厂
  ([`ab32eae`](https://github.com/garmin954/xarm_upgrader/commit/ab32eae6aaf2a4877adf7d334b574f3a5561704b))

- **设备**: 新增架构读取与设备锁协议
  ([`cc3da29`](https://github.com/garmin954/xarm_upgrader/commit/cc3da295d820697865ea2e2ce54c294b3a62f06f))

- **诊断**: 新增只读设备版本诊断脚本
  ([`a30d2e2`](https://github.com/garmin954/xarm_upgrader/commit/a30d2e2da8f6db3988cf0445936247a48f48e834))

- **身份**: 实现DG1000身份读取与校验
  ([`f4ca682`](https://github.com/garmin954/xarm_upgrader/commit/f4ca6829a54eca3108b189263ab6dbc752542d2f))

- **进度**: 新增可注入的进度日志端口
  ([`4a89628`](https://github.com/garmin954/xarm_upgrader/commit/4a89628c173fbdb2d7dbf9033191280a0d646867))

- **选包**: 新增固件包校验与统一选包解析器
  ([`5ef3583`](https://github.com/garmin954/xarm_upgrader/commit/5ef35836c19a7cc7efeda494f7e582863ce17c73))

- **配置**: 新增 allow_arm_models 临时放宽 XI1305 机型门禁
  ([`f55177b`](https://github.com/garmin954/xarm_upgrader/commit/f55177bd4c44169366baf2562c8b0b0d61a55af6))

- **重启**: 实现整机重启与重连等待
  ([`2097c6f`](https://github.com/garmin954/xarm_upgrader/commit/2097c6fd220708c9319394d675721a713332ea12))

- **重启**: 新增 --reboot 主动重启控制器命令
  ([`7cccdff`](https://github.com/garmin954/xarm_upgrader/commit/7cccdffbc056c00d8977b10a0b3817fad4b1a9fc))

- **门禁**: 升级组合收紧为 XS1305 + DG1000
  ([`eddf6c7`](https://github.com/garmin954/xarm_upgrader/commit/eddf6c7743718f0cfc06df562d807a781aca3cf4))

- **预检**: 实现 build_plan 生成完整升级计划
  ([`6c36db4`](https://github.com/garmin954/xarm_upgrader/commit/6c36db4976a69ea575cf3cf4cd707f8bf0ec0004))

- **预检**: 新增 Safe/PWR 次版本一致性提示并处理预检期取消
  ([`bfc9a57`](https://github.com/garmin954/xarm_upgrader/commit/bfc9a57a631c355e1842d57e74996ab196ed9cd3))

- **预检**: 新增默认关闭的受控预检 CO0 能力
  ([`dd3bf16`](https://github.com/garmin954/xarm_upgrader/commit/dd3bf165f6ef3ff1199225c837d3e949063e8c0d))

- **驱动**: 新增驱动板BIN包选择规则
  ([`ed82067`](https://github.com/garmin954/xarm_upgrader/commit/ed82067afafa37d72855d786ed7010b52a12e778))

- **驱动**: 移植控制器端烧写工具调用封装
  ([`ebbc088`](https://github.com/garmin954/xarm_upgrader/commit/ebbc088aa9a8ea4c931edfa5b667292a66c9c67b))

### Refactoring

- **CLI**: 移除安全例外的临时命令行开关
  ([`904c545`](https://github.com/garmin954/xarm_upgrader/commit/904c5453d00f90087ab86b26b4763e606c0e03cb))

- **orchestrator**: 收敛单设备阶段中止路径
  ([`c992c93`](https://github.com/garmin954/xarm_upgrader/commit/c992c93434a8d9cb1251875c66a3ebbf0031159d))

- **probes**: 诊断脚本共用 probe runner
  ([`c3c6198`](https://github.com/garmin954/xarm_upgrader/commit/c3c6198c62cae4c8e70257e38ab62cb623d2447c))

- **Studio**: 收拢安装事务为单一模块
  ([`e945034`](https://github.com/garmin954/xarm_upgrader/commit/e945034c38bff4e63b4e376d980b2abae51521cc))

- **version**: 版本严格读取收敛到 reader
  ([`00c0478`](https://github.com/garmin954/xarm_upgrader/commit/00c04785188eaa3208adfe96179611c538a46181))

- **入口**: 拆分 CLI 运行时与目标、配置、输出状态
  ([`36afefb`](https://github.com/garmin954/xarm_upgrader/commit/36afefb629af26298c02f3efd83af1717efa46b5))

- **控制器**: 将 dg1000 设备适配层通用化为 xarm_controller
  ([`dd3bf16`](https://github.com/garmin954/xarm_upgrader/commit/dd3bf165f6ef3ff1199225c837d3e949063e8c0d))

- **架构**: 收敛重复实现与依赖方向
  ([`c37b55e`](https://github.com/garmin954/xarm_upgrader/commit/c37b55e204477b9a706d5ffbb9aba97ee56b3031))

- **架构**: 架构识别与支持范围策略移入 Domain
  ([`1dce01e`](https://github.com/garmin954/xarm_upgrader/commit/1dce01e1f3c723053c91be4633ce9edd9aa88623))

- **版本读取**: 改用 CO0 辅助模式并移除 SN 轴数交叉校验
  ([`4664fce`](https://github.com/garmin954/xarm_upgrader/commit/4664fce79968ffe0e9d1cad3d225a7a6837aa679))

- **解锁**: 改用交互式输入确认删除STALE锁
  ([`b549f69`](https://github.com/garmin954/xarm_upgrader/commit/b549f69b7936f8cd051893f1479e03a1d56c3e3e))

- **计划**: 冻结 UpgradePlan/UpgradeItem 并清理死字段
  ([`28c4461`](https://github.com/garmin954/xarm_upgrader/commit/28c446153591f69fd55869cec11f3e6a9bbc49c6))

- **项目**: 更名为 xarm-upgrader 并补充安装说明
  ([`537675a`](https://github.com/garmin954/xarm_upgrader/commit/537675afa5e6ff402235d7aa85bafc47ab51ff02))

- **预检**: 拆分本地校验、设备快照与计划装配
  ([`ca52c7a`](https://github.com/garmin954/xarm_upgrader/commit/ca52c7ae723053c492c46549d88abe7532536b26))

- **预检**: 收敛 CO0 版本读取窗口为共享模块
  ([`1a07b09`](https://github.com/garmin954/xarm_upgrader/commit/1a07b09e9e10a42d8911f17af17fe289ece25ae9))

### Testing

- **批次**: 补充 H14 单台失败隔离与 H13 真机记录
  ([`c536892`](https://github.com/garmin954/xarm_upgrader/commit/c53689226fc47717370efd5413b424d6a47cd90f))

- **探针**: 新增 H44 受控预检 CO0 真机探针
  ([`dd3bf16`](https://github.com/garmin954/xarm_upgrader/commit/dd3bf165f6ef3ff1199225c837d3e949063e8c0d))

- **硬件**: 新增 H26-H30 故障注入探针与真机记录
  ([`7bb7d6b`](https://github.com/garmin954/xarm_upgrader/commit/7bb7d6ba42c823967efa807e0b914c188886b1cf))

- **身份**: 新增DG1000身份校验单元测试
  ([`0fdd817`](https://github.com/garmin954/xarm_upgrader/commit/0fdd8172818f3c7d95a683e56f27ae797e9163a1))

- **驱动**: 新增 H21 真实 flash.py 输出解析回放与探针
  ([`ad9cbac`](https://github.com/garmin954/xarm_upgrader/commit/ad9cbacd54795574416b496d01c2da5a672630dd))

- **驱动**: 新增 H25 板号范围拒绝真机探针
  ([`9c3dcbb`](https://github.com/garmin954/xarm_upgrader/commit/9c3dcbb038656275743e85fbc714c69f450f7f26))
