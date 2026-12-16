# RELEASING.md — 版本发布流程

本项目的版本号、`CHANGELOG.md`、Git tag 与 GitHub Release 由
`python-semantic-release` 根据 Conventional Commits 自动生成。发布由
`.github/workflows/release.yml` 在 `main` 分支执行，不依赖人工手写版本日志。

## 1. 提交规范

提交标题采用 Conventional Commits：

```text
<type>(<scope>): <description>
```

常用类型与版本影响：

| 类型 | 版本影响 | 示例 |
|---|---|---|
| `feat` | minor | `feat(flash): 驱动烧写按 common.retry 重试` |
| `fix` | patch | `fix(ssh): 正式连接默认接受未知主机密钥` |
| `perf` | patch | `perf(parse): 减少重复正则解析` |
| `docs` / `refactor` / `test` / `chore` / `ci` / `build` | 不发布 | `docs: 更新发布说明` |

破坏性变更在类型后加 `!` 或使用 `BREAKING CHANGE:` footer：

```text
feat(config)!: 移除 command_timeout_s 配置项

BREAKING CHANGE: command_timeout_s 改为代码常量，旧配置文件会被拒绝。
```

当前处于 `0.x` 阶段（`allow_zero_version = true`、`major_on_zero = false`）：
破坏性变更只提升 minor，不会自动跳到 `1.0.0`；需要正式 `1.0.0` 时由维护者
显式决定。

## 2. 自动发布流程

`.github/workflows/release.yml` 在以下时机运行：

- `main` 分支 push 或合入变更：先运行完整测试矩阵，通过后执行发布；
- Pull Request：只运行测试、Lint 与类型检查，不发布；
- 手动 `workflow_dispatch`（`main` 分支）：与 push 相同。

发布任务执行 `semantic-release version`，依次完成：

1. 从 Git 历史计算下一个语义化版本；
2. 更新 `src/xarm_upgrader/_version.py` 的 `__version__`（`pyproject.toml`
   通过 `project.dynamic` 读取该值，包版本只有这一个来源）；
3. 生成或更新 `CHANGELOG.md`；
4. 执行 `python -m build` 生成 wheel 与 sdist 到 `dist/`；
5. 提交 `chore(release): vX.Y.Z`，创建 `vX.Y.Z` tag 并推送到远端；
6. 创建 GitHub Release，上传 `dist/*` 构建产物，Release Notes 与
   `CHANGELOG.md` 使用同一版本内容。

如果没有 `feat` / `fix` / `perf` 或破坏性变更，发布任务不会创建新版本。

### 首次接入已有版本

`python-semantic-release` 只根据 Git tag 计算下一版本；如果仓库已有版本号
（例如 `_version.py` 为 `0.1.8`）但还没有任何 tag，首次发布会从 `0.0.0`
计算并可能把版本降回 `0.1.0`。接入前应先以当前版本创建基线 tag 并推送：

```bash
git tag -a v0.1.8 -m "v0.1.8"
git push origin v0.1.8
```

之后只有新的 `feat` / `fix` / `perf` / 破坏性提交才会触发下一个版本。

## 3. 本地检查与预演

在本地开发环境安装开发依赖：

```bash
python -m pip install -e ".[dev]"
```

只查看下一个版本，不修改文件、不推送：

```bash
semantic-release version --print
```

完整预演（不写文件、不提交、不推送）：

```bash
semantic-release --noop version
```

本地实际执行发布（需要具备仓库写权限和 `GH_TOKEN`，且工作区干净）：

```bash
export GH_TOKEN=<有 contents:write 权限的 GitHub Token>
semantic-release version
```

通常不需要本地发布，合并到 `main` 后由 GitHub Actions 自动完成。

## 4. 配置与权限

发布相关配置位于 `pyproject.toml` 的 `[tool.semantic_release]`：

- `version_variables = ["src/xarm_upgrader/_version.py:__version__"]`；
  `pyproject.toml` 使用 `dynamic = ["version"]`，通过
  `[tool.setuptools.dynamic]` 读取 `xarm_upgrader._version.__version__`；
- `tag_format = "v{version}"`；
- `build_command = "python -m build"`；
- `publish.dist_glob_patterns = ["dist/*"]`，构建产物上传到 GitHub Release。

Workflow 只需要内置 `GITHUB_TOKEN`（`contents: write`），不需要额外
PAT，也不需要把任何密码或私钥写入仓库。如果 `main` 分支启用了分支保护，
需要允许 GitHub Actions（或 `github-actions[bot]`）推送发布提交与 tag，
否则需要改用受控 PAT 或 Release PR 流程。

## 5. 版本安装

发布后可以固定 tag 安装：

```bash
python -m pip install "xarm-upgrader[device] @ git+https://github.com/garmin954/xarm_upgrader.git@v0.1.0"
```

`CHANGELOG.md` 记录每个版本包含的变更；GitHub Releases 页面提供同样内容
与 wheel/sdist 下载。
