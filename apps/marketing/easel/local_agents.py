# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""探测本机已装的 AI agent CLI，并把「能直接用」的那些接进 Easel。

为什么需要：Easel 默认要求用户填一个 LLM API key。但本机常常已经装着 Claude Code、
Gemini CLI、Codex、OpenCode 这类 agent CLI，它们自己维护着登录态 —— 这种情况用户
完全不需要再配 key。

OpenClaw（Easel 的底座）对其中两类有原生后端，会把 CLI 的登录态直接当成模型来源：
  * ``claude-cli``  ← Claude Code（anthropic 插件）
  * ``google-gemini-cli`` ← Gemini CLI（google 插件）
其余 CLI（codex / opencode / qwen …）OpenClaw 目前没有内置 provider；探测出来是为了
在界面上如实展示「本机有什么、哪些能直接用」，而不是假装支持。

设计上刻意与 AionUi 的「先探测后配置」一致：先告诉用户现成有什么，再谈要不要填 key。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path, PurePosixPath

from .harnesses.base import HarnessError

# 已知的 agent CLI 及其在 OpenClaw 里的后端 id。
# openclaw_provider 为 None 表示：能探测到，但 OpenClaw 没有原生 provider（不可直接接入）。
KNOWN_AGENT_CLIS: tuple[dict[str, object], ...] = (
    {
        "id": "claude-code",
        "label": "Claude Code",
        "commands": ("claude",),
        "openclaw_provider": "claude-cli",
        # openclaw.json 里的 provider 键名与后端 id 不同名：CLI 后端 = claude-cli，
        # 配置块 = anthropic（models.providers.anthropic）。
        "config_provider": "anthropic",
        "login_hint": "在终端运行 claude 完成登录后，本机即无需再填 API Key。",
    },
    {
        "id": "gemini-cli",
        "label": "Gemini CLI",
        "commands": ("gemini",),
        "openclaw_provider": "google-gemini-cli",
        "config_provider": "google",
        "login_hint": "在终端运行 gemini 完成登录后，本机即无需再填 API Key。",
    },
    {
        "id": "codex",
        "label": "Codex CLI",
        "commands": ("codex",),
        "openclaw_provider": None,
        "config_provider": None,
        "login_hint": "Codex CLI 登录态暂未被底座识别为模型来源，可用其自身命令直接使用。",
    },
    {
        "id": "opencode",
        "label": "OpenCode",
        "commands": ("opencode",),
        "openclaw_provider": None,
        "config_provider": None,
        "login_hint": "OpenCode 登录态暂未被底座识别为模型来源，可用其自身命令直接使用。",
    },
    {
        "id": "qwen-code",
        "label": "Qwen Code",
        "commands": ("qwen",),
        "openclaw_provider": None,
        "config_provider": None,
        "login_hint": "Qwen Code 登录态暂未被底座识别为模型来源，可用其自身命令直接使用。",
    },
    {
        "id": "copilot-cli",
        "label": "GitHub Copilot CLI",
        "commands": ("copilot",),
        # 底座的 copilot-proxy 是连到 localhost:3000 的本地代理 provider（cliBackends
        # 为空），跟「本机装了 copilot CLI」没有因果关系 —— 装了 CLI 也不代表能免 key
        # 用，所以要另起代理服务。这里如实标为不支持，避免给出假的「一键接入」。
        "openclaw_provider": None,
        "config_provider": None,
        "login_hint": "Copilot 走底座的 copilot-proxy 需要另行运行本地代理（默认 localhost:3000），不能用本机 CLI 登录态免 key。",
    },
)


def _openclaw_config_path() -> Path:
    """OpenClaw 配置位置：与 web/app.py、doctor 同一个真相源。

    之前这里是独立实现（自己的 EASEL_OPENCLAW_CONFIG 变量 + Path.home() 兜底），
    跟 easel.openclaw_workspace.config_path()（EASEL_OPENCLAW_STATE_DIR）是两套
    不一致的覆盖机制：真实场景下用户设了 EASEL_OPENCLAW_STATE_DIR 换配置目录，
    这里的探测/已接入判断仍然读旧默认位置——而 web/app.py 的写入（声明 provider、
    切主模型）已经改走 config_path()，读写对不上，「一键接入」会显示没生效或
    重复接入同一个 provider。统一委托给 config_path()，一处覆盖全生效。
    """
    from easel.openclaw_workspace import config_path
    return config_path()


def _agent_configuration() -> tuple[set[str], str]:
    try:
        data = json.loads(_openclaw_config_path().read_text(encoding="utf-8-sig"))
        providers = (data.get("models") or {}).get("providers") or {}
        defaults = (data.get("agents") or {}).get("defaults") or {}
        model = defaults.get("model") or {}
        primary = model.get("primary") if isinstance(model, dict) else model
        return set(providers) if isinstance(providers, dict) else set(), primary if isinstance(primary, str) else ""
    except (AttributeError, OSError, ValueError):
        return set(), ""


def catalog_for_provider(openclaw_provider: str | None) -> list[dict[str, object]]:
    """读底座插件清单，返回某 CLI 后端的可选模型目录。

    数据源：openclaw 安装目录下 extensions/<插件>/openclaw.plugin.json 的
    modelCatalog.providers[<provider>].models[]（claude-cli 9 个、
    google-gemini-cli 10 个）。给前端下拉列表用，用户接入后不用手打模型名。
    找不到插件文件 / 无该 provider 时返回空列表 —— 前端退化为文本框，不猜。
    """
    if not openclaw_provider:
        return []
    plugin_dirs = [
        Path(__file__).resolve().parent.parent / "node_modules" / "openclaw" / "dist" / "extensions",
        Path.home() / ".npm-global" / "lib" / "node_modules" / "openclaw" / "dist" / "extensions",
    ]
    if executable := shutil.which("openclaw"):
        plugin_dirs.append(Path(executable).resolve().parent / "dist" / "extensions")
    # 注意：插件清单里 providers 的键 ≠ CLI 后端 id —— claude-cli 后端的模型挂在
    # "claude-cli" 键下，而 google 插件挂在 "google" 键下（真机验证发现）。
    provider_key_map = {"claude-cli": "claude-cli", "google-gemini-cli": "google"}
    # 插件目录名：claude-cli 后端在 anthropic 插件里，google-gemini-cli 在 google 插件里。
    plugin_map = {"claude-cli": "anthropic", "google-gemini-cli": "google"}
    ext = plugin_map.get(openclaw_provider)
    if not ext:
        return []
    for base in plugin_dirs:
        manifest = base / ext / "openclaw.plugin.json"
        if not manifest.is_file():
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        catalog_key = provider_key_map.get(openclaw_provider, openclaw_provider)
        prov = ((data.get("modelCatalog") or {}).get("providers") or {}).get(catalog_key) or {}
        models = []
        for m in prov.get("models") or []:
            if isinstance(m, dict) and m.get("id"):
                models.append({
                    "id": m["id"],
                    "name": m.get("name") or m["id"],
                    "contextWindow": m.get("contextWindow"),
                })
        return models
    return []


def detect_local_agents() -> list[dict[str, object]]:
    """扫一遍 PATH，返回每个已知 agent CLI 的探测结果。

    字段：
      id / label            标识与展示名
      installed             是否在 PATH 上找到
      command / path        命中的可执行名与绝对路径
      openclaw_provider     底座的 provider id（None = 无原生后端）
      usable_without_key    True 表示「装了就能不填 API key 用」（需 provider 且已接入）
      configured            该 provider 是否已出现在 openclaw.json 里
      login_hint            给用户的一句话说明
    """
    configured, primary = _agent_configuration()
    primary_provider, _, primary_model = primary.partition("/")
    out: list[dict[str, object]] = []
    for spec in KNOWN_AGENT_CLIS:
        found_cmd = ""
        found_path = ""
        for cmd in spec["commands"]:  # type: ignore[union-attr]
            p = shutil.which(cmd)  # type: ignore[arg-type]
            if p:
                found_cmd, found_path = cmd, p
                break
        provider = spec["openclaw_provider"]
        config_provider = spec.get("config_provider")
        installed = bool(found_path)
        selected = bool(primary_model and provider == primary_provider)
        is_configured = selected or bool(config_provider and config_provider in configured)
        out.append({
            "id": spec["id"],
            "label": spec["label"],
            "installed": installed,
            "command": found_cmd,
            "path": found_path,
            # 只有「有原生后端」的 CLI 才可能免 key 使用；其余如实标注不支持。
            "openclawProvider": provider,
            "configProvider": config_provider,
            "supported": provider is not None,
            "configured": is_configured,
            "selected": selected,
            "selectedModel": primary_model if selected else "",
            "usableWithoutKey": bool(installed and provider is not None),
            "loginHint": spec["login_hint"],
            # 可选模型目录（有后端的 CLI 才有；空列表 = 前端退化为手填）。
            "models": catalog_for_provider(provider),  # type: ignore[arg-type]
        })
    return out


def summarize_local_agents() -> dict[str, object]:
    """给界面/doctor 用的摘要：本机装了哪些、其中哪些能免 key 用。"""
    agents = detect_local_agents()
    installed = [a for a in agents if a["installed"]]
    usable = [a for a in installed if a["usableWithoutKey"]]
    return {
        "agents": agents,
        "installedCount": len(installed),
        "usableWithoutKeyCount": len(usable),
        "usableWithoutKey": [a["id"] for a in usable],
    }

# DSH provider routes retain the official CLI's own login storage.
DSH_LOCAL_ROUTES = {'claude-code': 'supermarketing-claude-cli',
                    'gemini-cli': 'supermarketing-gemini-cli'}
DSH_LOCAL_NAMESPACE = 'marketing-local-cli'


class LocalAgentInputError(HarnessError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


# npm places Windows shims next to its installed dependency directory.
_DSH_NPM_CLI_PACKAGES = {'claude': '@anthropic-ai/claude-code', 'gemini': '@google/gemini-cli'}


def _windows_dsh_cli_entry(launcher: Path, command: str) -> Path | None:
    package_name = _DSH_NPM_CLI_PACKAGES.get(command)
    if package_name is None:
        return None
    modules = launcher.parent.parent if launcher.parent.name == '.bin' else launcher.parent / 'node_modules'
    package = modules / package_name
    try:
        manifest = json.loads((package / 'package.json').read_text(encoding='utf-8-sig'))
        if not isinstance(manifest, dict) or manifest.get('name') != package_name:
            return None
        metadata = manifest.get('bin')
        value = metadata.get(command) if isinstance(metadata, dict) else None
        if not isinstance(value, str) or any(character in value for character in ':\x00\r\n'):
            return None
        relative = PurePosixPath(value.replace('\\', '/'))
        if relative.is_absolute() or '..' in relative.parts:
            return None
        entry = package.joinpath(*relative.parts)
        if entry.suffix.lower() in ('.exe', '.js', '.cjs', '.mjs') and entry.is_file():
            return entry
    except (OSError, ValueError):
        return None
    return None


def _dsh_cli_command(command: str, environment: dict[str, str], executable: str | None = None) -> list[str]:
    """Resolve the installed executable or its official npm bin without running a shim."""
    path = executable or shutil.which(command, path=environment.get('PATH'))
    if not path:
        return []
    launcher = Path(path)
    if launcher.suffix.lower() in ('.cmd', '.bat'):
        entry = _windows_dsh_cli_entry(launcher, command)
        if entry is None:
            return []
        if entry.suffix.lower() == '.exe':
            return [str(entry.resolve())]
        adjacent_node = launcher.parent / 'node.exe'
        node = environment.get('SUPERMARKETING_NODE') or (str(adjacent_node) if adjacent_node.is_file() else
            shutil.which('node', path=environment.get('PATH')))
        return [str(Path(node).resolve()), str(entry.resolve())] if node else []
    resolved = launcher.resolve()
    try:
        with resolved.open('rb') as stream:
            first = stream.readline(512)
        if first.startswith(b'#!') and b'node' in first:
            node = environment.get('SUPERMARKETING_NODE') or shutil.which('node', path=environment.get('PATH'))
            return [str(Path(node).resolve()), str(resolved)] if node else []
    except OSError:
        return []
    return [str(resolved)]


def _probe_dsh_cli(identifier: str, environment: dict[str, str]) -> dict[str, object]:
    """Inspect local help only; never request inference or copy authentication material."""
    import subprocess
    spec = next(item for item in KNOWN_AGENT_CLIS if item['id'] == identifier)
    executable = shutil.which(str(spec['commands'][0]), path=environment.get('PATH'))
    command = _dsh_cli_command(str(spec['commands'][0]), environment, executable) if executable else []
    row = {'id': identifier, 'label': spec['label'], 'installed': bool(executable),
           'command': spec['commands'][0], 'path': command[-1] if command else executable or '',
           'runtimeProvider': DSH_LOCAL_ROUTES.get(identifier), 'openclawProvider': spec['openclaw_provider'],
           'configProvider': spec.get('config_provider'), 'supported': False,
           'configured': False, 'usableWithoutKey': False, 'models': [],
           'loginHint': spec['login_hint'], 'argv': command}
    if identifier not in DSH_LOCAL_ROUTES:
        return row
    if identifier == "claude-code" and environment.get("CLAUDECODE"):
        from .harnesses.dsh import NESTED_CLAUDE_CODE_HINT

        row["loginHint"] = NESTED_CLAUDE_CODE_HINT
        return row
    if not command:
        if not executable:
            row['loginHint'] = '未检测到 CLI，请安装并在终端完成登录。'
        else:
            row['loginHint'] = '已检测到 CLI，但无法解析其官方启动入口，请检查安装或 Node。'
        return row
    try:
        result = subprocess.run([*command, '--help'], env=environment, capture_output=True,
                                text=True, timeout=15, check=False)
        required = ('--safe-mode', '--json-schema', '--input-format', '--no-session-persistence') if identifier == 'claude-code' else ('--output-format', '--prompt')
        supported = result.returncode == 0 and all(flag in result.stdout for flag in required)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        supported = False
    row.update(supported=supported, usableWithoutKey=supported,
               models=[{'id': 'default', 'name': 'CLI 原生默认模型'}] if supported else [],
               loginHint=(spec['login_hint'] if supported else 'CLI 无法启动或缺少所需无工具模式，请检查 Node 与 CLI 版本。'))
    return row


async def _dsh_local_state(peer) -> tuple[dict, dict]:
    description = await peer.call('settings/describe', {})
    namespaces = {item['ns']: item for item in description.get('namespaces', [])}
    if DSH_LOCAL_NAMESPACE not in namespaces or 'agent-default-model' not in namespaces:
        raise HarnessError('DSH 尚未加载本机 CLI 模型插件，请检查 SuperMarketing 构建与启动配置')
    return namespaces[DSH_LOCAL_NAMESPACE], namespaces['agent-default-model']


async def summarize_dsh_local_agents(environment: dict[str, str]) -> dict[str, object]:
    """Return CLI discovery together with acknowledged DSH configuration state."""
    import asyncio
    import os
    from .harnesses.dsh import _Peer
    env = {**os.environ, **environment}
    agents = await asyncio.gather(*(asyncio.to_thread(_probe_dsh_cli, str(spec['id']), env)
                                   for spec in KNOWN_AGENT_CLIS))
    async with _Peer(env) as peer:
        local, default = await _dsh_local_state(peer)
    profiles = local['value'].get('providers', {})
    for agent in agents:
        profile = profiles.get(agent['id'])
        argv = agent.pop('argv')
        agent['configured'] = profile is not None
        agent['selected'] = bool(agent['runtimeProvider'] and
                                 default['value'].get('provider') == agent['runtimeProvider'])
        model = profile.get('model', 'default') if profile is not None else None
        if model is not None:
            agent['models'] = [{'id': model, 'name': 'CLI 原生默认模型' if model == 'default' else model}]
        if agent['runtimeProvider']:
            # Only check the discovered CLI. DSH would start the saved argv instead,
            # so a successful PATH probe alone cannot prove the saved route is ready.
            if not agent['supported']:
                agent['startupStatus'] = 'unavailable'
            elif (agent['configured'] or agent['selected']) and (
                profile is None or profile.get('command') != argv
                or (agent['selected'] and default['value'].get('model') != model)
            ):
                agent['startupStatus'] = 'reapply'
            else:
                agent['startupStatus'] = 'ready'
    usable = [row for row in agents if row['usableWithoutKey']]
    return {'agents': agents, 'installedCount': sum(bool(row['installed']) for row in agents),
            'usableWithoutKeyCount': len(usable), 'usableWithoutKey': [row['id'] for row in usable]}


async def enable_dsh_local_agent(identifier: str, model: str, environment: dict[str, str]) -> dict[str, object]:
    """Register the resolved CLI in DSH, select its model, and verify both acknowledged writes."""
    import asyncio
    import os
    from .harnesses.dsh import _Peer
    if not any(spec['id'] == identifier for spec in KNOWN_AGENT_CLIS):
        raise LocalAgentInputError(f'未知的本机 agent：{identifier}', 404)
    if identifier not in DSH_LOCAL_ROUTES:
        raise LocalAgentInputError('此本机 Agent 尚未提供 DSH 免 Key 接入')
    chosen = model.strip() or 'default'
    if len(chosen) > 240 or any(ord(character) < 32 for character in chosen):
        raise LocalAgentInputError('本机 Agent 模型名称无效')
    env = {**os.environ, **environment}
    agent = await asyncio.to_thread(_probe_dsh_cli, identifier, env)
    if not agent['installed'] or not agent['supported']:
        raise LocalAgentInputError(str(agent['loginHint']))
    async with _Peer(env) as peer:
        local, default = await _dsh_local_state(peer)
        value = {'command': agent['argv'], 'model': chosen}
        await peer.call('settings/mutate', {'ns': local['ns'], 'expectedRevision': local['revision'],
            'ops': [{'op': 'set', 'path': ['providers', identifier], 'value': value}]})
        selection = {'provider': DSH_LOCAL_ROUTES[identifier], 'model': chosen}
        await peer.call('settings/mutate', {'ns': default['ns'], 'expectedRevision': default['revision'],
            'ops': [{'op': 'set', 'path': [key], 'value': item} for key, item in selection.items()]
                   + [{'op': 'unset', 'path': ['reasoningEffort']}]})
        actual, current = await _dsh_local_state(peer)
        if actual['value'].get('providers', {}).get(identifier) != value or any(
                current['value'].get(key) != item for key, item in selection.items()):
            raise HarnessError('DSH 本机 Agent 配置回读不一致，请刷新状态后重试')
    agent.pop('argv', None)
    agent.update(configured=True, selected=True, startupStatus='ready', models=[{'id': chosen, 'name': chosen}])
    return {'ok': True, 'agent': agent, 'primary': selection['provider'] + '/' + selection['model'],
            'note': '已接入 DSH；使用 CLI 本身的登录态，下一轮会话生效。'}
