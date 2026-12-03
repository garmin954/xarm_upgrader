# 需求回写：版本读取接口修正

- 日期：2026-12-02
- 来源：`xarm_new_product_tool` 生产代码、xArm SDK `1.18.11`、`192.168.1.76` 只读实机采样
- 状态：**待需求方确认并合并回需求/验收文档**
- 影响模块：Firmware、Safe、PWR；End IO 的读取方式不变
- 关联记录：`docs/MODULES.md §2`、`docs/REUSE_MAP.md §3`、`docs/protocol-confirmation.md §8.4`

## 0. 结论摘要

| 模块 | 当前需求/记录的写法 | 修正后写法 | 依据 |
|---|---|---|---|
| Firmware | `get_version()` | `xarm.version_number`，拼接为 `major.minor.revision` | 生产代码 + SDK 属性 + 实机采样 |
| Safe | 取 `get_tgpio_version()` 的后三段 | `arm.get_power_board_version()` 返回列表的**后 3 位** | 生产代码 + SDK + 实机采样 |
| PWR | 取 `get_tgpio_version()` 的前三段 | `arm.get_power_board_version()` 返回列表的**前 3 位** | 生产代码 + SDK + 实机采样 |
| End IO | `get_tgpio_version()` | **不变** | 生产代码 + SDK |

关键点：`get_tgpio_version()` 是末端 IO（tool GPIO）版本，**不包含安全板或电源板版本**；安全/电源版本必须从 `get_power_board_version()` 的 6 个整数中切分。

## 1. 修正一：固件当前版本改用 `xarm.version_number`

### 1.1 问题

需求记录中把固件版本来源写成 `get_version()`。该方法确实存在，但返回的是复合串，不是版本号：

```python
# xarm/wrapper/xarm_api.py:1178-1185
def get_version(self):
    # :return: tuple((code, version))
    return self._arm.get_version()
```

```python
# xarm/x3/base.py:2192-2198
def get_version(self):
    ret = self.arm_cmd.get_version()
    ret[0] = self._check_code(ret[0])
    if ret[0] == 0:
        version = ''.join(list(map(chr, ret[1:])))
        self._version = version[:version.find('\0')]
    return ret[0], self._version
```

实机返回为：

```text
(0, "7,7,XS1303,DG1000,v2.7.110")
```

其中各字段是 `axis,device_type,arm_sn,control_box_sn,version`，不能直接当作 `major.minor.revision` 使用。

生产工具的写法是读取属性并自行拼接：

```python
# robot_test_cmd.py:215-216
current_firmware_version = '.'.join(
    map(str, GLOBAL.XArm.xarm.version_number))
```

SDK 属性定义：

```python
# xarm/wrapper/xarm_api.py:202-208
@property
def version_number(self):
    # :return: (major_version_number, minor_version_number, revision_version_number)
    return self._arm.version_number
```

```python
# xarm/x3/base.py:545-546
@property
def version_number(self):
    return self._major_version_number, self._minor_version_number, self._revision_version_number
```

实机采样：`xarm.version_number == (2, 7, 110)`，格式化为 `2.7.110`，与 `get_version()` 复合串末尾的 `v2.7.110` 一致。

### 1.2 建议回写文本

> 固件当前版本通过 `xarm.version_number` 读取，返回 `(major, minor, revision)`，格式化为 `major.minor.revision`（例如 `2.7.110`）。不得把 `get_version()` 的返回字符串当作版本号；`get_version()` 返回 `(code, "axis,device_type,arm_sn,control_box_sn,vX.Y.Z")`，仅可用于诊断或兼容性日志。

### 1.3 实现约束

- 连接成功后读取 `version_number`；必须验证为 3 个非负整数，且不能把默认值 `(0, 0, 0)` 当作有效版本。
- 读取失败或格式异常时阻断，不得回退到 `get_version()` 的字符串猜测。
- 版本比较、major 规则和包选择统一使用解析后的 `Version` 对象。

## 2. 修正二：安全/电源版本改用 `arm.get_power_board_version()`

### 2.1 问题

需求记录中把安全/电源版本写成对 `get_tgpio_version()` 结果的切片。`get_tgpio_version()` 是末端 IO 板的 tool GPIO 版本，与安全板、电源板无关：

```python
# xarm/wrapper/xarm_api.py:2541-2548
def get_tgpio_version(self):
    """Get tool gpio version, only for debug"""
    return self._arm.get_tgpio_version()
```

```python
# xarm/x3/gpio.py:50-...
def get_tgpio_version(self):
    versions = ['*', '*', '*']
    ret1 = self.arm_cmd.tgpio_addr_r16(0x0801)
    ...
```

安全/电源版本来自独立的 `get_power_board_version()`，返回 6 个整数：

```python
# xarm/x3/xarm.py:1682-1685
def get_power_board_version(self):
    ret = self.arm_cmd.get_power_board_version()
    ret[0] = self._check_code(ret[0])
    return ret[0], ret[1:]
```

生产工具按以下方式切分：

```python
# robot_test_cmd.py:432
ret, version = GLOBAL.XArm.xarm.arm.get_power_board_version()

# robot_test_cmd.py:449  电源 = 前 3 位
pwr_version = '.'.join(list(map(str, version))[:3])

# robot_test_cmd.py:482  安全 = 后 3 位
safe_version = '.'.join(list(map(str, version))[3:])
```

实机采样：`(0, [5, 6, 11, 5, 6, 15])` → 电源 `5.6.11`，安全 `5.6.15`。

注意：`get_power_board_version()` 位于内部 `XArm` 对象上，生产代码通过 `xarm.arm.get_power_board_version()` 调用；新项目应在 SDK 适配器中封装，不让业务层直接依赖该层级。

### 2.2 建议回写文本

> 电源版本取 `xarm.arm.get_power_board_version()` 返回列表的前 3 位，安全版本取后 3 位，分别拼接为 `major.minor.revision`。`get_tgpio_version()` 只用于末端 IO 板，不得用于安全或电源版本。`get_power_board_version()` 必须检查 `ret == 0`，且返回列表长度至少为 6、元素可解析为整数；任一条件不满足即阻断。

### 2.3 实现约束

- 生产代码直接切片，未检查 `ret`、长度或元素类型；新项目必须补齐这些校验。
- 当前实机返回长度为 6。若未来返回长度变化，按“无法解析”阻断，不得截断或补零。
- 安全/电源的版本比较、包选择和重启后复检都使用同一套切片规则。
- End IO 仍使用 `get_tgpio_version()`，并沿用现有规则：`ret == 0` 且版本可解析，`'*.*.*'` 视为无效并阻断。

## 3. 对验收与测试的影响

需求方确认后，验收用例至少包含：

1. `version_number=(2, 7, 110)` → `2.7.110`。
2. `get_version()=(0, "7,7,XS1303,DG1000,v2.7.110")` 不被解析为版本号。
3. `get_power_board_version()=(0, [5, 6, 11, 5, 6, 15])` → 电源 `5.6.11`、安全 `5.6.15`。
4. `get_power_board_version()` 返回 `ret != 0`、长度不足 6、含非整数 → 阻断。
5. `get_tgpio_version()` 返回 `(10, "*.*.*")` → 末端版本无效并阻断，不得用于 Boot ID 或安全/电源版本。
6. `version_number=(0, 0, 0)` 或读取失败 → 阻断，视为未取得固件版本。

## 4. 证据索引

| 事实 | 位置 |
|---|---|
| 固件版本属性返回三元组 | `xarm/wrapper/xarm_api.py:202-208`、`xarm/x3/base.py:545-546` |
| `get_version()` 返回 `(code, 复合串)` | `xarm/x3/base.py:2192-2198` |
| 生产固件版本拼接 | `xarm_new_product_tool/command/robot_test_cmd.py:215-216` |
| 末端 IO 版本接口 | `xarm/wrapper/xarm_api.py:2541-2548`、`xarm/x3/gpio.py:50` |
| 安全/电源版本接口 | `xarm/x3/xarm.py:1682-1685` |
| 生产电源/安全切片 | `xarm_new_product_tool/command/robot_test_cmd.py:432,449,482` |
| 实机返回值 | `docs/protocol-confirmation.md §8.4` |

## 5. 待需求方确认

- [ ] 确认固件版本表述改为 `xarm.version_number`，并明确 `get_version()` 仅用于诊断。
- [ ] 确认安全/电源版本改为 `get_power_board_version()` 前 3 位 / 后 3 位。
- [ ] 确认 `get_tgpio_version()` 在需求中只对应 End IO，不承担安全/电源版本读取。
- [ ] 确认上述接口同时用于升级前读取和重启后复检。
- [ ] 确认 XS1305 实机采样完成前，不把该机型标记为已验证；本次实机样本为 XS1303，且采样时处于急停状态，安全/电源版本有效，关节/末端版本无效。
