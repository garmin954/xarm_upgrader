"""旧项目已知缺陷的集中回归守卫。

本文件不重复各模块已有的行为测试，而是用**静态扫描**把"不得再出现的写法"
固化成可执行的检查。这样：
- 新增代码若重新引入旧缺陷，测试会直接失败；
- 不再需要靠人工 grep 来验收 ``REUSE_MAP.md §12`` 的检查清单。

每一条检查都对应一个旧项目的真实缺陷，见注释里的文件行号。

扫描范围：``src/xarm_upgrader/`` 下的全部 ``.py``。测试代码与脚本不在范围内，
因为测试本身需要写出"旧写法"作为反例。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "xarm_upgrader"


def _source_files() -> list[Path]:
    """返回全部生产源码文件，按路径排序以保证失败信息稳定。"""
    return sorted(SRC_ROOT.rglob("*.py"))


def _relative(path: Path) -> str:
    return path.relative_to(SRC_ROOT).as_posix()


@pytest.fixture(scope="module")
def sources() -> list[tuple[str, str, ast.Module]]:
    """读取并解析全部源码一次。"""
    parsed: list[tuple[str, str, ast.Module]] = []
    for path in _source_files():
        text = path.read_text(encoding="utf-8")
        parsed.append((_relative(path), text, ast.parse(text, filename=str(path))))
    return parsed


# ---------------------------------------------------------------------------
# 1. 回滚命令被拼成一条（remote_cmd.py:493-497 缺逗号）
# ---------------------------------------------------------------------------


def test_rollback_commands_are_separately_executed() -> None:
    """回滚必须逐条下发，不能出现在同一条远程命令里。

    旧代码三条字符串缺逗号被 Python 隐式拼接成一条
    ``sudo rm -rf <software> sudo mv ... sudo chown ...``，
    结果新目录与备份一起被删。

    用 AST 检查 ``_rollback`` 里的 ``commands`` 元组：必须是 3 个独立元素，
    而不是一个隐式拼接出来的长字符串。
    """
    import ast

    module = SRC_ROOT / "upgrades" / "studio" / "installer.py"
    tree = ast.parse(module.read_text(encoding="utf-8"), filename=str(module))
    rollback_functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_rollback"
    ]
    assert len(rollback_functions) == 1, "studio installer must define _rollback exactly once"
    tuples = [
        node
        for node in ast.walk(rollback_functions[0])
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "commands" for target in node.targets)
        and isinstance(node.value, ast.Tuple)
    ]
    assert len(tuples) == 1, "expected exactly one commands tuple inside _rollback"
    assert len(tuples[0].value.elts) == 3, (
        "rollback must be three separate tuple elements; a single implicitly "
        "concatenated string would delete both software and software-bak"
    )


def test_studio_rollback_runs_three_commands(tmp_path: Path) -> None:
    """行为层回归：失败时回滚恰好产生三条独立命令。"""
    from tests.unit.test_studio_installer import (
        INSTALL_FAILURE_FRAGMENT,
        REMOTE_BACKUP_DIR,
        REMOTE_SOFTWARE_DIR,
        FakeDevice,
        _context,
        _package,
    )
    from xarm_upgrader.domain.models.commands import RemoteCommandResult
    from xarm_upgrader.upgrades.studio.installer import StudioInstaller

    device = FakeDevice()
    device.fail_on[INSTALL_FAILURE_FRAGMENT] = RemoteCommandResult(1, stderr="boom")

    StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    commands = [command for command, _ in device.commands]
    rm_index = commands.index(f"rm -rf {REMOTE_SOFTWARE_DIR}")
    assert commands[rm_index : rm_index + 3] == [
        f"rm -rf {REMOTE_SOFTWARE_DIR}",
        f"mv {REMOTE_BACKUP_DIR} {REMOTE_SOFTWARE_DIR}",
        f"chown -R uf:uf {REMOTE_SOFTWARE_DIR}",
    ]
    # 任何单条命令里都不允许出现第二条命令的动词
    for command in commands:
        assert not (command.startswith("rm -rf") and " mv " in command), (
            f"rm and mv were concatenated: {command!r}"
        )


# ---------------------------------------------------------------------------
# 2. json.loads(encoding=...)（remote_cmd.py:145,155 等）
# ---------------------------------------------------------------------------


def test_no_json_loads_with_encoding_keyword(sources: list[tuple[str, str, ast.Module]]) -> None:
    """``json.loads(data, encoding=...)`` 在 Python 3.9+ 抛 TypeError。

    旧项目多处这样写，升级到 3.9+ 直接崩溃。新项目一律只传文本。
    """
    offenders: list[str] = []
    for name, _text, tree in sources:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute) or func.attr not in {"loads", "load"}:
                continue
            if not isinstance(func.value, ast.Name) or func.value.id != "json":
                continue
            if any(keyword.arg == "encoding" for keyword in node.keywords):
                offenders.append(f"{name}:{node.lineno}")
    assert not offenders, f"json.loads/load called with encoding=: {offenders}"


def test_json_load_never_reads_a_file_object_directly(
    sources: list[tuple[str, str, ast.Module]],
) -> None:
    """``json.load`` 只允许出现在已知文本来源上，不得直接读二进制文件对象。

    旧缺陷的根源是 ``json.load(f, encoding=...)``：把打开的文件直接交给
    ``json`` 并试图用 3.9 已移除的 ``encoding`` 参数补救。``encoding``
    关键字本身已由上一个测试拦截；这里额外禁止把 ``open(...)`` 的结果直接
    传进 ``json.load``——要么读成文本再 ``json.loads``，要么显式处理编码。
    """
    offenders: list[str] = []
    for name, _text, tree in sources:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (
                isinstance(func, ast.Attribute)
                and func.attr == "load"
                and isinstance(func.value, ast.Name)
                and func.value.id == "json"
            ):
                continue
            for argument in node.args:
                if (
                    isinstance(argument, ast.Call)
                    and isinstance(argument.func, ast.Name)
                    and argument.func.id == "open"
                ):
                    offenders.append(f"{name}:{node.lineno}")
    assert not offenders, f"json.load called on a raw open() file: {offenders}"


# ---------------------------------------------------------------------------
# 3. 无超时的远程命令 / 上传（ssh.py:212 未传 timeout）
# ---------------------------------------------------------------------------


def test_every_remote_call_passes_timeout(sources: list[tuple[str, str, ast.Module]]) -> None:
    """``execute_command`` / ``upload_file`` 必须显式传 ``timeout_s``。

    旧 ``SSHTransport.exec_command`` 未传 timeout，``readlines()`` 可无限等待。
    这里用 AST 扫描全部调用点，新增代码若漏传会立即失败。
    """
    offenders: list[str] = []
    watched = {"execute_command", "upload_file", "execute", "upload"}
    for name, _text, tree in sources:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            method = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if method not in watched:
                continue
            keywords = {keyword.arg for keyword in node.keywords}
            if "timeout_s" not in keywords:
                offenders.append(f"{name}:{node.lineno} {method}()")
    assert not offenders, f"remote call without timeout_s: {offenders}"


def test_subprocess_calls_in_scripts_have_timeout() -> None:
    """``scripts/`` 下的 ``subprocess.run`` 必须带 ``timeout``。

    ``scripts/check.py`` 是例外：它依次运行质量门禁，本身由 CI 的超时控制；
    预演脚本会执行安装脚本，必须有硬超时。
    """
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    offenders: list[str] = []
    for path in sorted(scripts.rglob("*.py")):
        if path.name == "check.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute) or func.attr not in {"run", "Popen", "call"}:
                continue
            if not isinstance(func.value, ast.Name) or func.value.id != "subprocess":
                continue
            keywords = {keyword.arg for keyword in node.keywords}
            if "timeout" not in keywords:
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, f"subprocess call without timeout: {offenders}"


# ---------------------------------------------------------------------------
# 4. 框架耦合（GLOBAL / gen.coroutine / report_que / distutils）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("token", "why"),
    [
        ("GLOBAL", "旧项目的全局单例；新项目显式传参"),
        ("gen.coroutine", "Tornado 协程装饰器；新项目全同步"),
        ("report_que", "旧项目向 GUI 推送消息的队列"),
        ("distutils", "Python 3.12 已移除"),
    ],
)
def test_forbidden_tokens_are_absent(
    sources: list[tuple[str, str, ast.Module]], token: str, why: str
) -> None:
    """禁止 token 只能出现在注释/docstring 的说明里，不能出现在代码中。

    说明性提及（例如 "不用 GLOBAL 单例"）允许；这里排除注释与字符串常量后
    再检查，避免误报。
    """
    offenders: list[str] = []
    for name, _text, tree in sources:
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and token == "GLOBAL"
                and isinstance(node.value, ast.Name)
                and node.value.id == "GLOBAL"
            ):
                offenders.append(f"{name}:{node.lineno} GLOBAL.{node.attr}")
            if isinstance(node, ast.Name) and node.id == token:
                offenders.append(f"{name}:{node.lineno} name")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if token in alias.name:
                        offenders.append(f"{name}:{node.lineno} import {alias.name}")
            if isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if token in module or any(token in alias.name for alias in node.names):
                    offenders.append(f"{name}:{node.lineno} from {module}")
    assert not offenders, f"forbidden token {token!r} ({why}) found: {offenders}"


def test_no_tornado_coroutine_decorators(sources: list[tuple[str, str, ast.Module]]) -> None:
    """``@gen.coroutine`` / ``@run_new_loop`` 等装饰器不得出现。"""
    offenders: list[str] = []
    for name, _text, tree in sources:
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                target = decorator.func if isinstance(decorator, ast.Call) else decorator
                label = None
                if isinstance(target, ast.Attribute):
                    label = f"{getattr(target.value, 'id', '?')}.{target.attr}"
                elif isinstance(target, ast.Name):
                    label = target.id
                if label in {"gen.coroutine", "run_new_loop", "xarm_is_connected"}:
                    offenders.append(f"{name}:{node.lineno} @{label}")
    assert not offenders, f"tornado-style decorators found: {offenders}"


# ---------------------------------------------------------------------------
# 5. known_hosts 删除与自动信任（ssh.py:162-164）
# ---------------------------------------------------------------------------


def test_known_hosts_is_never_removed(sources: list[tuple[str, str, ast.Module]]) -> None:
    """不得删除用户 ``~/.ssh/known_hosts``。

    旧代码在主机密钥冲突时直接删除该文件；新项目改为拒绝连接并报错。
    """
    offenders: list[str] = []
    for name, text, tree in sources:
        if "known_hosts" not in text:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute):
                continue
            if func.attr not in {"remove", "unlink", "rmtree"}:
                continue
            # 实参里出现 known_hosts 字面量或变量名即视为违规
            arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
            for argument in arguments:
                rendered = ast.dump(argument)
                if "known_hosts" in rendered:
                    offenders.append(f"{name}:{node.lineno} {func.attr}(...)")
    assert not offenders, f"known_hosts deletion found: {offenders}"


def test_unknown_host_keys_are_rejected_by_default() -> None:
    """默认必须使用 ``RejectPolicy``，``AutoAddPolicy`` 只能显式开启。"""
    from xarm_upgrader.infrastructure.ssh.paramiko_transport import ParamikoSshTransport

    transport = ParamikoSshTransport()
    assert transport._allow_unknown_host_key is False

    explicit = ParamikoSshTransport(allow_unknown_host_key=True)
    assert explicit._allow_unknown_host_key is True


# ---------------------------------------------------------------------------
# 6. 凭据：2026-12-04 项目负责人明确要求改为硬编码固定密码
# ---------------------------------------------------------------------------
#
# 原规则（AGENTS.md 第 12/17 条）禁止任何硬编码密码。当前版本按负责人
# 决策改为把两代固件的固定密码集中在 credentials.py；本组测试相应收缩为
# "密码只能出现在那一个模块"，其余防线保持不变。

_CREDENTIALS_MODULE = "infrastructure/ssh/credentials.py"
_ALLOWED_PASSWORD_NAMES = frozenset({"NEW_FIRMWARE_PASSWORD", "LEGACY_FIRMWARE_PASSWORD"})


def test_password_literals_are_confined_to_the_credentials_module(
    sources: list[tuple[str, str, ast.Module]],
) -> None:
    """只有 ``credentials.py`` 的固定常量可以持有密码字面量。

    ``password=`` 关键字实参在任何文件里都不允许——密码不能绕过
    ``resolve_password()`` 直接传给传输层。
    """
    offenders: list[str] = []
    for name, _text, tree in sources:
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
                and node.value.value
            ):
                for target in node.targets:
                    if not (isinstance(target, ast.Name) and "password" in target.id.lower()):
                        continue
                    allowed = name == _CREDENTIALS_MODULE and target.id in _ALLOWED_PASSWORD_NAMES
                    if not allowed:
                        offenders.append(f"{name}:{node.lineno} assignment {target.id}")
            if isinstance(node, ast.Call):
                for keyword in node.keywords:
                    if (
                        keyword.arg
                        and "password" in keyword.arg.lower()
                        and isinstance(keyword.value, ast.Constant)
                        and isinstance(keyword.value.value, str)
                        and keyword.value.value
                    ):
                        offenders.append(f"{name}:{node.lineno} keyword")
    assert not offenders, f"hardcoded password literal outside credentials.py: {offenders}"


def test_password_values_appear_only_in_the_credentials_module(
    sources: list[tuple[str, str, ast.Module]],
) -> None:
    """固定密码的字符串值不得被复制到其它源码文件。"""
    from xarm_upgrader.infrastructure.ssh import credentials

    secrets = (
        credentials.NEW_FIRMWARE_PASSWORD,
        credentials.LEGACY_FIRMWARE_PASSWORD,
    )
    for name, text, _tree in sources:
        if name == _CREDENTIALS_MODULE:
            continue
        for secret in secrets:
            assert secret not in text, f"{name} duplicates a fixed password"


def test_credentials_are_fixed_constants() -> None:
    """行为层：密码只由固件代际决定，不再读取环境变量。"""
    from xarm_upgrader.infrastructure.ssh.credentials import (
        LEGACY_FIRMWARE_PASSWORD,
        NEW_FIRMWARE_PASSWORD,
        resolve_password,
    )

    assert resolve_password(new_firmware=True) == NEW_FIRMWARE_PASSWORD
    assert resolve_password(new_firmware=False) == LEGACY_FIRMWARE_PASSWORD
    assert NEW_FIRMWARE_PASSWORD != LEGACY_FIRMWARE_PASSWORD


# ---------------------------------------------------------------------------
# 7. echo '<脚本>' > file（firmware.py:306、remote_cmd.py:458）
# ---------------------------------------------------------------------------


def test_no_echo_heredoc_script_writing(sources: list[tuple[str, str, ast.Module]]) -> None:
    """不得用 ``echo '<脚本>' > file`` 写脚本。

    ``echo "..." >> log`` 是脚本内部写日志，允许；被禁止的是把脚本正文
    通过 ``echo`` + 重定向落到文件。
    """
    offenders: list[str] = []
    for name, _text, tree in sources:
        docstrings = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if id(node) in docstrings:
                # docstring 里说明"不要用 echo 写脚本"是允许的
                continue
            for line in node.value.splitlines():
                if "echo '" in line and ">" in line:
                    offenders.append(f"{name}:{node.lineno}")
    assert not offenders, f"echo-based script writing found: {offenders}"


def test_scripts_are_uploaded_via_sftp(tmp_path: Path) -> None:
    """行为层：Studio 安装脚本必须经 ``upload_file`` 上传，不得走 echo。"""
    from tests.unit.test_studio_installer import (
        FakeDevice,
        _context,
        _package,
    )
    from xarm_upgrader.upgrades.studio.installer import (
        REMOTE_SCRIPT_PATH as STUDIO_SCRIPT,
    )
    from xarm_upgrader.upgrades.studio.installer import StudioInstaller

    device = FakeDevice()
    StudioInstaller().install(device, _context(tmp_path), _package(tmp_path))

    assert any(remote == STUDIO_SCRIPT for _, remote in device.uploads)
    assert not any("echo '" in command for command, _ in device.commands)


# ---------------------------------------------------------------------------
# 8. 配置文件读取不得用 json.load(f, encoding=...)（parse.py:299）
# ---------------------------------------------------------------------------


def test_config_loader_decodes_explicitly() -> None:
    """``configparser.read`` 必须显式传 ``encoding``，不依赖平台默认编码。"""
    loader_source = (SRC_ROOT / "config" / "loader.py").read_text(encoding="utf-8")
    assert 'parser.read(config_path, encoding="utf-8-sig")' in loader_source


# ---------------------------------------------------------------------------
# 9. 验收清单可执行化
# ---------------------------------------------------------------------------


def test_reuse_map_checklist_is_code_enforced() -> None:
    """本文件的检查项应与 ``REUSE_MAP.md §12`` 的清单一一对应。

    这是一条**文档一致性**测试：清单新增条目时，应同步在此处登记扫描规则，
    避免"清单打了勾但代码没人守"。
    """
    reuse_map = (SRC_ROOT.parents[1] / "docs" / "REUSE_MAP.md").read_text(encoding="utf-8")
    covered_phrases = (
        "GLOBAL",
        "gen.coroutine",
        "report_que",
        "硬编码密码",
        "known_hosts",
        "json.loads(encoding=)",
        "echo",
        "超时",
        "取最高版本",
    )
    for phrase in covered_phrases:
        assert phrase in reuse_map, f"{phrase!r} is not mentioned in REUSE_MAP.md"
