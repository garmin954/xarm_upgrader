# GPUI Kit Lab

一个基于 **gpui-kit 0.9.1** 的桌面应用示例，把日常桌面应用最常用的四类能力做成可运行的页面：

- **图标** — 内置 Lucide 图标、尺寸 / 颜色控制、自定义 SVG 字节内嵌
- **菜单** — 标题栏应用菜单栏、下拉菜单、右键菜单、系统原生菜单
- **托盘** — 原生系统托盘图标、托盘菜单、双击恢复、关闭窗口隐藏到托盘
- **通知** — 信息 / 成功 / 警告 / 错误四类 Toast，可投递到系统通知中心
- **组件** — 用 GPUI canvas、SVG 与动画实现的视觉效果：流光边框卡片与平铺水印
- **多语言** — 中文 / English / Русский / 한국어 / 日本語，标题栏地球按钮运行时切换

窗口使用 gpui-kit 的自绘标题栏，侧边栏切换「概览 / 组件 / 图标 / 菜单 / 托盘 / 通知」六个页面；界面文案、应用菜单、托盘菜单与通知都会跟随当前语言。

## 运行

需要 Rust 1.90+（本机验证使用 1.98）与 Windows / macOS / Linux。

```sh
cd gpui-kit-demo
cargo run
```

首次构建会编译 GPUI 的渲染与文本栈，耗时较长；`Cargo.toml` 已对重量级依赖开启 debug 优化。

> 本文在 **Windows 11** 上完整验证（图标、应用菜单、托盘菜单、应用内通知、Windows 系统通知、关闭到托盘）。
> macOS 需要签名并放在受信任位置的 `.app`；Linux 需要 GTK / libappindicator（`tray-icon` 在 Linux 上的默认后端）以及 XDG 通知守护进程。

## 快捷键

| 快捷键 | 行为 |
| --- | --- |
| `Ctrl+Q` | 退出应用 |
| `Ctrl+H` | 最小化到托盘 |
| `Ctrl+Shift+T` | 切换浅色 / 深色主题 |
| `Ctrl+I` | 发送应用内通知 |
| `Ctrl+Shift+S` | 发送系统通知 |
| `F1` | 关于 |

## 项目结构

```text
gpui-kit-demo/
├─ .cargo/
│  └─ config.toml          # MSVC 静态 CRT（发布包不依赖 VC++ 运行库）
├─ assets/
│  ├─ brand.svg            # 通过 include_bytes! 内嵌的界面品牌图标
│  ├─ app-icon.svg         # Windows 应用图标源文件（256×256）
│  ├─ app.ico              # 多尺寸 exe / 安装器图标（脚本生成）
│  └─ app-256.png          # 256px 预览图（脚本生成）
├─ installer/
│  ├─ packaging.iss        # Inno Setup 6 安装脚本
│  └─ ChineseSimplified.isl # 简体中文安装界面
├─ locales/
│  └─ app.yml              # 五种语言的文案（rust-i18n _version: 2）
├─ scripts/
│  ├─ generate-icon.py     # app-icon.svg -> app.ico（rsvg-convert + Pillow）
│  ├─ build-installer.ps1  # release 构建 + ISCC 打包
│  └─ make-update-manifest.ps1 # 生成 dist\latest.json（版本 + SHA-256）
├─ src/
│  ├─ main.rs              # 应用启动、Action 处理器、应用菜单、快捷键、i18n 初始化
│  ├─ app.rs               # 窗口级 UI：标题栏 / 侧边栏 / 状态栏 / 导航 / 语言选择
│  ├─ app/pages/           # 六个页面：概览 / 组件 / 图标 / 菜单 / 托盘 / 通知
│  ├─ actions.rs           # actions! 定义与主题 / 通知 / 窗口辅助函数
│  ├─ beam.rs              # 流光边框：圆角矩形周长参数化 + canvas 绘制 + 循环动画
│  ├─ i18n.rs              # Language 枚举、locale 切换与翻译辅助函数
│  ├─ logging.rs           # tracing subscriber：debug 写 stderr，release 写滚动文件
│  ├─ tray.rs              # tray-icon 集成 + 事件桥接 + 程序化托盘图标
│  ├─ update.rs            # 检查清单 / 下载 / SHA-256 校验 / 拉起安装器
│  └─ watermark.rs         # 水印：运行时生成 SVG 平铺文字 + canvas 绘制
├─ build.rs                # 把 app.ico 和版本信息嵌入 Windows exe
└─ Cargo.toml
```

## 打包与安装（Windows）

### 应用图标

`build.rs` 用 `winresource` 把 `assets/app.ico` 和版本信息编译进 exe。Windows 的
任务栏 / Alt-Tab / 开始菜单图标都取自 exe 资源（GPUI 的 `WindowOptions::icon`
仅对 X11 生效），所以这一步同时解决窗口和任务栏图标。

修改 `assets/app-icon.svg` 后重新生成 ICO：

```sh
pip install pillow
choco install rsvg -y        # 提供 rsvg-convert
python scripts/generate-icon.py
cargo build --release
```

`assets/app.ico` 包含 16 / 24 / 32 / 48 / 64 / 128 / 256 七个尺寸，使用传统
DIB 条目，兼容 rc.exe 与 Inno Setup。

### Inno Setup 安装包

gpui-kit 本身不生成安装包：`gpui-shell bundle` 只面向脚本化的 gpui-shell 应用，
Windows 产物是便携 zip；官方 Windows 打包文档使用的是 **Inno Setup**。

安装 Inno Setup 6：

```sh
winget install --id JRSoftware.InnoSetup -e
```

一条命令完成 release 构建 + 安装包：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-installer.ps1
```

输出：`dist\GPUI-Kit-Lab-Setup-<版本>.exe`。

安装器行为：

- 安装到 `%ProgramFiles%\GPUI Kit Lab`（需要管理员权限）
- 开始菜单快捷方式 + 可选桌面快捷方式
- 自动写入“设置 → 应用”卸载项（Inno Setup 托管）
- 检测并关闭正在运行的 `gpui-kit-demo.exe`（`CloseApplications=force`）
- 静默安装：`Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART`
- 也支持按用户安装（无需管理员）：`Setup.exe /CURRENTUSER`
- 静默卸载：`"%ProgramFiles%\GPUI Kit Lab\unins000.exe" /VERYSILENT`
- 中英文界面，按系统语言自动选择
- 安装完成后以原用户身份（非管理员）启动应用（`runasoriginaluser`）

`packaging.iss` 里的 `AppId` 是固定 GUID，升级时会覆盖旧版本而不是新增一条
安装记录。正式发布前建议用 `signtool` 先签 `gpui-kit-demo.exe` 再打包，这样
签名也会进入安装包。

`.cargo/config.toml` 启用了 `+crt-static`，安装包在未装 VC++ 运行库的干净
Windows 上也能直接运行。通知所需的 AppUserModelID 由 GPUI 在首次运行时写入
`HKCU\Software\Classes\AppUserModelId\...`，安装器无需额外注册。

### 应用内更新流程

gpui-kit 不内置更新器；对 Inno Setup 安装，安装器拥有文件、快捷方式和卸载
记录，因此应用**不会替换自己的 exe**，只负责：

```text
帮助 → 检查更新
   ↓  HTTPS 拉取 latest.json
版本比较（semver）
   ↓  有新版本
下载新版 Setup.exe → SHA-256 校验
   ↓  校验通过
启动安装器（/SILENT /UPDATERESTART）
   ↓  Inno: CloseApplications=force 关闭应用
应用被关闭 → 升级 → [Run] 按 /UPDATERESTART 启动新版本
```

发现新版本后，通知中会出现“下载并安装”按钮；下载并校验通过后出现“立即安装
并重启”。校验失败时不会运行安装包，当前版本保持可用。

**发布一个新版本：**

```powershell
# 1. 修改 Cargo.toml 的 version（例如 0.2.0）
# 2. 构建安装包
powershell -ExecutionPolicy Bypass -File scripts\build-installer.ps1

# 3. 生成清单（版本从安装包文件名读取，SHA-256 自动计算）
powershell -ExecutionPolicy Bypass -File scripts\make-update-manifest.ps1 `
    -BaseUrl https://downloads.example.com/gpui-kit-lab `
    -Notes "本次更新内容"

# 4. 把 dist\GPUI-Kit-Lab-Setup-0.2.0.exe 和 dist\latest.json 上传到 BaseUrl
```

清单格式（`dist\latest.json`）：

```json
{
  "version": "0.2.0",
  "url": "https://downloads.example.com/gpui-kit-lab/GPUI-Kit-Lab-Setup-0.2.0.exe",
  "sha256": "64 位十六进制摘要",
  "notes": "本次更新内容",
  "published_at": "2026-11-12T08:00:00Z"
}
```

应用默认从 `src/update.rs` 的 `DEFAULT_MANIFEST_URL` 读取清单。该常量默认
**留空**：未配置时点击「检查更新」会提示如何配置，而不是请求一个占位域名
再得到一个令人困惑的 404。发布前填入真实 HTTPS 清单地址，或设置
`GPUI_KIT_DEMO_UPDATE_URL` 环境变量覆盖（GUI 需要从设置了该变量的终端启动）。

**本地联调（不打开 GUI 也能验证核心流程）：**

```powershell
# 1. 编译一个更高版本号的安装包用于测试
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" `
    /DAppVersion=0.2.0 /DAppVersion4=0.2.0.0 installer\packaging.iss

# 2. 生成清单
powershell -ExecutionPolicy Bypass -File scripts\make-update-manifest.ps1 `
    -BaseUrl http://127.0.0.1:8765 -Notes "local test"

# 3. 另开终端启动本地 HTTP 服务
python -m http.server 8765 --directory dist

# 4. 检查 / 下载校验（debug 构建保留控制台）
$env:GPUI_KIT_DEMO_UPDATE_URL = "http://127.0.0.1:8765/latest.json"
cargo run -- --check-update
cargo run -- --download-update

# 5. 图形界面验证：帮助 → 检查更新
cargo run
```

**安全约定：**

- 生产环境的清单和安装包必须走 HTTPS；代码只允许 HTTP 访问 loopback。
- 每个安装包都校验 SHA-256；正式发布还应先用 `signtool` 签名 exe 和安装包。
- 升级使用固定 `AppId`，Inno Setup 会覆盖旧版本而不是产生第二条安装记录。
- 升级时更新器传入 `/UPDATERESTART`，安装器的 `ShouldRunAfterInstall` 在静默
  升级结束后启动新版本。GPUI 应用没有注册 Restart Manager，单靠
  `RestartApplications=yes` 不会自动重启它。

## 关键实现

### 一个依赖

```toml
gpui-kit = "0.9.1"
tray-icon = "0.26.1"
futures = "0.3"
rust-i18n = "4.2.4"
ureq = { version = "3", default-features = false, features = ["rustls"] }
semver = "1"
serde_json = "1"
sha2 = "0.10"
url = "2"
tracing = "0.1"
tracing-subscriber = { version = "0.3", features = ["env-filter"] }
tracing-appender = "0.2"
```

`gpui-kit` 统一带上 `gpui`、`gpui-base`、`gpui-component` 与 Lucide 图标资源，版本天然对齐；GPUI 通过 `use gpui_kit::*;` 使用，组件通过 `gpui_kit::component::*` 使用。

### 日志

GPUI 核心使用 `log`，gpui-base / gpui-component 使用 `tracing`。`src/logging.rs`
用 `tracing-subscriber` 统一接收两套记录（默认启用 `tracing-log` 桥接），
因此只需要一个 `RUST_LOG`：

```powershell
$env:RUST_LOG = "debug,gpui=warn,gpui_component=warn,gpui_base=warn"
cargo run
```

- 调试构建输出到 stderr；
- 发布构建没有 Windows 控制台，写入
  `%LOCALAPPDATA%\GPUI Kit Lab\logs\gpui-kit-lab.log.<日期>`（macOS 为
  `~/Library/Logs/GPUI Kit Lab/`，Linux 为 `~/.local/state/gpui-kit-lab/logs/`）；
- 业务代码统一使用 `tracing::info!` / `warn!` / `error!`，不要另装第二个全局 logger。

### 图标

```rust
use gpui_kit::component::{Icon, IconName, Sizable as _};

Icon::new(IconName::Bell).with_size(px(22.));
Icon::empty()
    .data(include_bytes!("../assets/brand.svg"))
    .text_color(cx.theme().primary);
```

内置图标来自 `gpui-kit-assets` 的默认 Lucide 子集；使用 `Icon::empty().data(..)` 内嵌 SVG 时不需要注册 `AssetSource`。

> **注意**：GPUI 把 SVG 渲染成单色 alpha 蒙版，再用 `text_color` 着色。因此自定义 SVG 里写死的颜色 / 渐变不会保留，应使用透明背景的线稿图形，并通过 `.text_color(...)` 控制颜色。`assets/brand.svg` 就是按这个规则写的。

### 菜单

应用菜单栏由 `AppMenuBar` 在自绘标题栏中渲染。它读取 gpui-base 的 `GlobalState`，因此设置平台菜单后需要同步一次：

```rust
cx.set_menus([Menu::new("文件").items([...])]);
if let Some(menus) = cx.get_menus() {
    GlobalState::global_mut(cx).set_app_menus(menus);
}
```

应用菜单栏、原生菜单和快捷键复用同一套 `actions!` Action，通过 `cx.on_action(...)` 全局处理，不依赖当前焦点落在哪个元素上；下拉 / 右键菜单既可以使用 Action，也可以直接挂 `on_click`。

PopupMenu（下拉 / 右键）支持图标、子菜单、勾选状态、禁用项和链接；`NativeMenu` 由操作系统绘制，可以超出窗口边界。

### 托盘

GPUI 核心不提供托盘 API，因此项目使用 `tray-icon`：

- `TrayIcon` 内部是 `Rc<RefCell<..>>`，不是 `Send` / `Sync`，创建在主线程并保存在 `thread_local` 中，避免被提前 Drop（Drop 会移除托盘图标）。
- 原生菜单与双击事件通过 `futures::channel::mpsc` 发送到 GPUI 前台任务；任务用 `window.activate_window()`、`window.minimize_window()`、`window.push_notification()` 更新 UI。
- 图标在启动时程序化生成（64×64 RGBA，渐变圆角方块 + 白色圆环），不依赖图片文件。
- 关闭主窗口时 `on_window_should_close` 返回 `false` 并最小化，实现「关闭到托盘」；退出入口在托盘菜单、应用菜单、快捷键和托盘页面。

Windows 下托盘图标可能出现在任务栏的溢出菜单中，这是系统行为。

### 通知

```rust
use gpui_kit::component::notification::{Notification, NotificationType};
use gpui_kit::component::WindowExt as _;

window.push_notification(
    Notification::success("保存成功").title("完成"),
    cx,
);
```

- 应用内 Toast 由窗口级 `Root` 自动挂载，无需手动渲染图层。
- `NotificationDelivery::InApp / System / InAppAndSystem` 控制投递位置，也可用 `.system()` / `.in_app_and_system()` 简写。
- 支持自动隐藏、位置（8 个 `Anchor`）、标题、图标、自定义内容、点击回调、带按钮的交互通知与按 ID 替换 / 移除。

Windows 系统通知必须在启动早期调用：

```rust
cx.set_app_identity("com.example.gpui-kit-lab", "GPUI Kit Lab");
```

macOS 需要签名并放在受信任位置的 `.app` 中运行；Linux 需要 XDG 通知守护进程。

### 主题

```rust
use gpui_kit::component::{Theme, ThemeMode};

Theme::change(ThemeMode::Dark, None, cx);
```

启动时调用 `Theme::sync_system_appearance(None, cx)` 跟随系统外观。

### 组件：流光边框

`src/beam.rs` 用 GPUI 的底层绘制 API 实现了一个沿圆角边框循环流动的光带：

```rust
canvas(
    |_, _, _| (),
    move |bounds, _, window, _| paint_beam(bounds, phase, accent, window),
)
.with_animation(
    "components-border-beam",
    Animation::new(Duration::from_millis(3_200)).repeat().with_max_fps(60.0),
    move |this, phase| this.child(/* 重新绘制当前相位 */),
)
```

实现要点：

- GPUI 没有 conic-gradient，因此把圆角矩形按**弧长**参数化（上边 → 右上角 → 右边 → …），可以沿周长取得任意位置的点与切线。
- 每一帧绘制 30 段由细到粗、由透明到高亮的四边形作为拖尾，再叠加更宽的柔光与彗星头部光晕；渐变由分段 alpha 近似。
- `AnimationExt::with_animation` 自动调度动画帧，并遵循系统的“减少动态效果”设置；`with_max_fps(60.0)` 限制重绘频率。
- 颜色来自 `cx.theme().chart_2`（主题图表蓝），浅色 / 深色主题切换后自动跟随。
- 几何部分有单元测试：周长、起点/切线、采样点始终落在边框上、首尾环绕无缝隙。

### 组件：水印

`src/watermark.rs` 用一张运行时生成的 SVG 把文字平铺成对角水印：

```rust
watermark("GPUI Kit Lab", tr("components.watermark_caption"), color)
    .into_any_element()
```

放在 `relative()` 容器的最后一个子元素位置，`inset_0()` 覆盖整个容器。

实现要点：

- GPUI 没有元素旋转，用文本元素拼斜纹需要大量绝对定位的文本；这里改为生成 SVG，在 `<g transform="translate(...) rotate(-24)">` 中放两行文字，再交给 GPUI 的 SVG 渲染器。
- SVG 的 `width` / `height` / `viewBox` 直接取自 `canvas` 的绘制 bounds，字号不随容器缩放；容器尺寸变化时按行列重新生成。
- `paint_svg` 把 SVG 栅格化成 alpha mask，再用传入的颜色（含透明度）着色，因此水印自动跟随浅色 / 深色主题。
- 缓存键包含 SVG 内容哈希，切换语言、修改文案或容器尺寸后都会重新栅格化。
- 列距按 CJK / ASCII 字符估算宽度，隔行偏移避免重复感；过扫描一行一列保证圆角处也被覆盖。
- 单元测试覆盖 SVG 尺寸、内容转义、列距估算与容器增大后的平铺数量。

### 多语言

支持 **中文（zh-CN）**、**English（en）**、**Русский（ru）**、**한국어（ko）**、**日本語（ja）** 五种语言，默认中文。标题栏右侧的地球按钮会列出各语言的原生名称并勾选当前语言，点击即可运行时切换，无需重启。

切换语言会同步更新：

- 侧边栏、五个页面、状态栏、按钮、提示气泡等所有界面文案；
- 标题栏里的应用菜单栏（重建 `cx.set_menus(...)` 并 `AppMenuBar::reload`）；
- 系统托盘的原生菜单与 tooltip（重建 `tray-icon` 菜单，菜单 ID 保持不变，因此事件处理无需重装）；
- 之后新产生的通知与托盘消息。

文案使用 `rust-i18n` 在编译期嵌入二进制：

```rust
// src/main.rs —— 必须在 crate 根调用
rust_i18n::i18n!("locales", fallback = "en");

// src/i18n.rs —— 运行时读取当前全局 locale
pub fn tr(key: impl AsRef<str>) -> SharedString {
    SharedString::from(rust_i18n::t!(key.as_ref()).to_string())
}
```

`locales/app.yml` 采用 `_version: 2` 格式，一个 key 对应全部语言：

```yml
_version: 2
nav.overview:
  zh-CN: "概览"
  en: "Overview"
  ru: "Обзор"
  ko: "개요"
  ja: "概要"
tray.error.menu:
  zh-CN: "创建托盘菜单失败：%{err}"
  en: "Failed to create the tray menu: %{err}"
  # ...
```

带变量的文案通过 `%{name}` 占位符与 `tr_args` 替换。`cargo test` 中的 `every_key_is_translated_in_every_language` 会扫描 locale 文件，确保每个 key 在五种语言下都有非空译文。

> `gpui-component` 自带 `en` / `ru` / `zh-CN` 三种内置组件文案；`ko` / `ja` 下组件库内部标签会回退到英文，本项目自己的文案仍是完整翻译。切换语言时只需要调用一次 `rust_i18n::set_locale`，组件库共享同一个全局 locale。

新增语言时：在 `Language` 枚举中加入变体，补上 `ALL`、`locale()`、`native_name()` 与 `from_locale()`，并为 `locales/app.yml` 的每个 key 增加对应语言的译文即可。

## 验证

```sh
cargo test      # 托盘图标 + 流光边框几何 + 水印 SVG + 五种语言文案完整性 / 占位符替换
cargo check
cargo run
```

## 参考

- gpui-kit 文档：<https://gpui-kit.com/>
- gpui-kit 仓库：<https://github.com/longbridge/gpui-kit>
- tray-icon：<https://crates.io/crates/tray-icon>
# xarm_update
