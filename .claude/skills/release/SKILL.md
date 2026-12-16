---
name: release
description: 检查并执行 xarm-upgrader 的语义化发布流程（版本号、CHANGELOG、tag、GitHub Release）。当用户要求准备、检查或发布新版本时使用。
---

# 发布检查流程

发布的事实来源是 `python-semantic-release` 配置（`pyproject.toml`）和
`.github/workflows/release.yml`。不要手工编写或修改 `CHANGELOG.md`、
版本号、tag 或 Release 内容；也不要绕过测试门禁。

## 步骤

1. 确认当前分支是 `main` 且工作区干净：

   ```bash
   git branch --show-current
   git status --short
   git fetch --tags origin
   ```

2. 运行完整检查：

   ```bash
   ruff check .
   mypy src
   python -m pytest -q
   ```

3. 预览下一个版本与变更（不修改文件）：

   ```bash
   semantic-release version --print
   semantic-release --noop version
   ```

4. 向用户汇报将发布的版本、tag、变更摘要和检查结果，得到明确确认后才
   创建发布。通常推荐合并到 `main` 后由 GitHub Actions 自动发布：

   ```bash
   git push origin main
   ```

   仅在用户明确要求本地发布且已设置具备 `contents: write` 权限的
   `GH_TOKEN` 时，才执行：

   ```bash
   semantic-release version
   ```

## 禁止事项

- 不得跳过测试、Lint 或类型检查强行发布；
- 不得手工移动或覆盖已有 tag，不得 force push；
- 不得在命令、日志或提交中写入密码、私钥或 Token；
- 不得用模型生成的文本替换 `CHANGELOG.md` 或 GitHub Release Notes。
