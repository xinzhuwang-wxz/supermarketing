"""Run the marketing application with its own DSH Web profile process."""
from __future__ import annotations

import argparse
import asyncio
import json
from collections import deque
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, build_opener
from urllib.error import URLError

from easel.runtime_control import (RuntimeControl, RuntimeControlError, redact_log,
                                   runtime_directory, runtime_lock, execution_environment)
from easel.tool_budget_config import (LEGACY_ENV, RECOVERY, REQUESTED_ENV, budget_entries, budget_state,
                                      migrate_tool_budget, tool_budget_settings)
from easel.shared_sessions import (
    configured_attachments, configured_sessions, initialize_local_sessions, new_local_workspace, shared_session_writer,
)

APP = Path(__file__).resolve().parent
REPO = APP.parents[1]


def connection_from_line(line: str, port: int) -> tuple[str, str] | None:
    """Accept only the expected loopback listener's advertised token URL."""
    for value in re.findall(r'https?://[^\s\x1b]+', line):
        try:
            url = urlsplit(value)
            tokens = parse_qs(url.query).get('token', [])
            if (url.scheme == 'http' and url.hostname in ('127.0.0.1', 'localhost', '::1')
                    and url.port == port and len(tokens) == 1 and tokens[0]):
                return f'{url.scheme}://{url.netloc}', tokens[0]
        except ValueError:
            continue
    return None


def stop_process(process: subprocess.Popen) -> None:
    """Stop an owned process group, allowing the runtime to flush its sessions."""
    if process.poll() is not None:
        return
    if os.name == 'nt':
        process.terminate()
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            process.wait(timeout=5)
            return
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait(timeout=5)


def ensure_local_cli_profile(runtime: Path, plugin: Path) -> None:
    """Initialize the editable profile layer without replacing saved user settings."""
    import yaml
    from yaml.nodes import MappingNode, ScalarNode, SequenceNode

    path = runtime / 'dsh/profiles/web/cordis.patch.yml'
    content = path.read_text(encoding='utf-8') if path.exists() else ''
    try:
        document = yaml.compose(content)
    except yaml.YAMLError as error:
        raise RuntimeError('DSH Web profile 配置损坏，原文件已保留') from error
    if document is not None and not isinstance(document, SequenceNode):
        raise RuntimeError('DSH Web profile patch 必须是列表，原文件已保留')

    def contains_plugin(node):
        if isinstance(node, MappingNode):
            if any(isinstance(key, ScalarNode) and key.value == 'id'
                   and isinstance(value, ScalarNode) and value.value == 'marketing-local-cli'
                   for key, value in node.value):
                return True
            return any(contains_plugin(value) for _, value in node.value)
        if isinstance(node, SequenceNode):
            return any(contains_plugin(value) for value in node.value)
        return False

    if document is not None and contains_plugin(document):
        return
    entry = {'insert': [{'id': 'marketing-local-cli', 'name': plugin.resolve().as_uri(), 'config': {}}]}
    if document is not None and document.flow_style:
        offset = document.end_mark.index - 1
        separator = ', ' if document.value else ''
        content = content[:offset] + separator + json.dumps(entry) + content[offset:]
    else:
        content = content.rstrip() + '\n' + yaml.safe_dump([entry], sort_keys=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(content, encoding='utf-8')
    temporary.replace(path)


def ensure_timed_question_profile(runtime: Path, preset: Path) -> None:
    """Seed marketing defaults and replace only inherited coding defaults."""
    import yaml
    from yaml.nodes import MappingNode, ScalarNode, SequenceNode

    path = runtime / 'dsh/profiles/web/cordis.patch.yml'
    content = path.read_text(encoding='utf-8') if path.exists() else ''
    try:
        document = yaml.compose(content)
    except yaml.YAMLError as error:
        raise RuntimeError('DSH Web profile 配置损坏，原文件已保留') from error
    if document is not None and not isinstance(document, SequenceNode):
        raise RuntimeError('DSH Web profile patch 必须是列表，原文件已保留')

    def field(node, key):
        if isinstance(node, MappingNode):
            return next((value for name, value in node.value
                         if isinstance(name, ScalarNode) and name.value == key), None)
        return None

    def marketing_defaults(entry):
        plugins = field(field(entry, 'config'), 'plugins')
        if not isinstance(plugins, SequenceNode):
            return False
        changed = False
        for plugin in plugins.value:
            identifier = getattr(field(plugin, 'id'), 'value', None)
            config = field(plugin, 'config')
            if identifier == 'agent-instructions':
                value = field(config, 'maxBytes')
                if isinstance(value, ScalarNode) and value.value == '65536':
                    value.value = '0'
                    changed = True
            elif identifier == 'persona':
                value = field(config, 'prefix')
                if isinstance(value, ScalarNode) and value.value == 'You are a coding agent powered by the {{model}} model.':
                    value.value = ('You are SuperMarketing, a marketing operations assistant powered by {{model}}. '
                                   'Carry out the user’s business task and deliver its results. Select and read the applicable marketing skill internally. '
                                   'Keep implementation steps in tool activity. Base content on confirmed facts; '
                                   'keep hypothetical examples hypothetical and leave unconfirmed business commitments for the user to decide.')
                    changed = True
        return changed

    for entry in document.value if document else []:
        identifier = field(entry, 'id')
        if isinstance(identifier, ScalarNode) and identifier.value == 'preset-standard':
            if marketing_defaults(entry):
                temporary = path.with_suffix('.tmp')
                temporary.write_text(yaml.serialize(document), encoding='utf-8')
                temporary.replace(path)
            return
    source = yaml.compose(preset.read_text(encoding='utf-8'))
    inserted = next((field(entry, 'insert') for entry in source.value if field(entry, 'insert')), None)
    if not isinstance(inserted, SequenceNode) or len(inserted.value) != 1:
        raise RuntimeError('无法读取 DSH standard preset')
    entry = inserted.value[0]
    marketing_defaults(entry)
    plugins = field(field(entry, 'config'), 'plugins')
    if not isinstance(plugins, SequenceNode):
        raise RuntimeError('DSH standard preset 缺少插件列表')
    question = next((plugin for plugin in plugins.value
                     if getattr(field(plugin, 'id'), 'value', None) == 'tool-ask-user'), None)
    if question is None:
        raise RuntimeError('DSH standard preset 缺少原生问答插件')
    question.value = [(key, value) for key, value in question.value if key.value != 'config']
    question.value.append((ScalarNode('tag:yaml.org,2002:str', 'config'),
                           yaml.compose('mode: timed\ntimeout: -1\n')))
    if document is not None and document.flow_style:
        fragment = yaml.serialize(SequenceNode('tag:yaml.org,2002:seq', [entry], flow_style=True)).strip()[1:-1]
        offset = document.end_mark.index - 1
        separator = ', ' if document.value else ''
        updated = content[:offset] + separator + fragment + content[offset:]
    else:
        updated = content.rstrip() + '\n' + yaml.serialize(SequenceNode('tag:yaml.org,2002:seq', [entry]))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(updated, encoding='utf-8')
    temporary.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='supermarketing web', description='Start SuperMarketing with DSH')
    parser.add_argument('--port', type=int, default=7860)
    parser.add_argument('--dsh-port', type=int, default=7861)
    parser.add_argument('--startup-timeout', type=float, default=120)
    parser.add_argument('--runtime-dir', type=Path)
    args = parser.parse_args(argv)
    if (not 0 < args.port < 65536 or not 0 < args.dsh_port < 65536
            or args.port == args.dsh_port or args.startup_timeout <= 0):
        parser.error('ports must be distinct, within 1..65535; timeout must be positive')
    node = os.environ.get('SUPERMARKETING_NODE') or shutil.which('node')
    if not node:
        parser.error('Node.js >=24.9 is required')
    try:
        version = subprocess.check_output([node, '--version'], text=True, timeout=10).strip().lstrip('v')
        valid_node = tuple(map(int, version.split('.')[:2])) >= (24, 9)
    except (OSError, ValueError, subprocess.SubprocessError):
        valid_node = False
    if not valid_node:
        parser.error('Node.js >=24.9 is required')
    cli = REPO / 'apps/cli/lib/bin.js'
    if not cli.is_file():
        parser.error('build DSH before starting SuperMarketing')
    if not (APP / 'web/frontend/dist/index.html').is_file():
        message = ('已切换到基础工作台。' if (APP / 'web/static/index.html').is_file() else '本机服务将显示工作台安装说明。')
        print(message + '请在项目根目录运行 npm --prefix apps/marketing/web/frontend run build。', file=sys.stderr)
    runtime = args.runtime_dir.expanduser().resolve() if args.runtime_dir else runtime_directory(APP)
    stop = threading.Event()
    handlers = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT, signal.SIGTERM):
            handlers[sig] = signal.signal(sig, lambda *_: stop.set())
    from easel.recovery_fence import CONTROL, running_writer, verify_restore_anchor

    operations = Path(os.environ.get("SUPERMARKETING_OPERATIONS_DIR") or runtime / "operations")
    try:
        verify_restore_anchor(operations, runtime=runtime)
        session_root = configured_sessions()
        attachment_root = configured_attachments(session_root)
        if (runtime / "operations" / CONTROL / "restore-origin.json").is_file():
            for name, expected in (
                ("SUPERMARKETING_OPERATIONS_DIR", runtime / "operations"),
                ("SUPERMARKETING_OUTPUTS_DIR", runtime / "outputs"),
            ):
                configured = os.environ.get(name)
                if configured and Path(configured).expanduser().resolve() != expected.resolve():
                    raise RuntimeControlError(f"恢复实例必须使用其独立目录，请清除 {name}")
            if session_root is not None and session_root.resolve() != (runtime / "dsh/sessions").resolve():
                raise RuntimeControlError("恢复实例须使用已归档的独立会话目录，请清除 SUPERMARKETING_DSH_SESSION_DIR")
            if attachment_root is not None and attachment_root.resolve() != (runtime / "dsh/attachments").resolve():
                raise RuntimeControlError("恢复实例须使用已归档的独立附件目录，请清除 SUPERMARKETING_DSH_ATTACHMENT_DIR")
        fresh = new_local_workspace(runtime, operations, session_root)
        with running_writer(operations, retain_while_inherited=True) as writer, runtime_lock(runtime), RuntimeControl(runtime, APP, stop) as control:
            if fresh:
                initialize_local_sessions(runtime)
            with (
                shared_session_writer(session_root, "web") as session_writer,
                shared_session_writer(attachment_root, "attachments") as attachment_writer,
            ):
                return run_services(node, cli, runtime, args, stop, control, writer, session_writer, attachment_writer)
    except (RuntimeControlError, RuntimeError, OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


def work_copy_preset(app):
    return {"id":"preset-marketing-work-copy", "name":"@deepseek-ai/dsh-agent-preset",
            "config":{"id":"marketing-work-copy", "order":90, "plugins":[
                {"id":"marketing-work-copy-guard","name":(app/"dsh/work-copy-guard.mjs").resolve().as_uri()}]}}


def dsh_child_environment(env):
    """Supply a non-secret sentinel only to the DSH child, never an ambient provider key."""
    from easel.harnesses.dsh_model_config import OLLAMA_LOCAL_REF, OLLAMA_LOCAL_PLACEHOLDER

    if OLLAMA_LOCAL_REF in env and env[OLLAMA_LOCAL_REF] != OLLAMA_LOCAL_PLACEHOLDER:
        raise RuntimeControlError('本机 Ollama 保留变量已被占用，请核对启动环境。原值已保留。')
    bypass = (env.get('no_proxy') or env.get('NO_PROXY') or '').split(',')
    bypass.append('127.0.0.1')
    bypass = ','.join(dict.fromkeys(value.strip() for value in bypass if value.strip()))
    return {**env, OLLAMA_LOCAL_REF: OLLAMA_LOCAL_PLACEHOLDER, 'no_proxy': bypass, 'NO_PROXY': bypass}


def flow_clock_preset(app):
    return {"id": "preset-marketing-flow-clock", "name": "@deepseek-ai/dsh-agent-preset",
            "config": {"id": "marketing-flow-clock", "order": 91, "plugins": [
                {"id": "marketing-flow-clock", "name": (app / "dsh/flow-clock.mjs").resolve().as_uri()}]}}


def run_services(node, cli, runtime, args, stop, control, writer, session_writer=None, attachment_writer=None):
    """Own both child handles until shutdown and publish only a ready connection."""
    env = execution_environment({**os.environ, 'DSH_HOME': str(runtime / 'dsh'),
           'DSH_AGENTS_HOME': str(runtime / 'agents'), 'SUPERMARKETING_ROOT': str(APP),
           'DSH_BUNDLED_SKILL_DIR': str(APP / 'skills' / 'builtin'),
           'SUPERMARKETING_RUNTIME_DIR': str(runtime),
           'EASEL_ROOT': str(APP), 'EASEL_AGENT_RUNTIME': 'dsh'})
    from easel.recovery_fence import CONTROL, RESTORE_ANCHOR_ENV, verify_restore_anchor

    anchor_pin = verify_restore_anchor(runtime / 'operations', runtime=runtime)
    if anchor_pin is not None:
        env[RESTORE_ANCHOR_ENV] = anchor_pin
    restored_outputs = runtime / 'outputs'
    restore_origin = runtime / 'operations' / CONTROL / 'restore-origin.json'
    outputs_available = restored_outputs.is_dir()
    if restore_origin.is_file():
        if not outputs_available:
            raise RuntimeControlError('恢复实例的产物目录不可用，请恢复原 outputs 目录后重试。')
        from easel.recovery import outputs_root_identity

        try:
            expected_outputs = json.loads(restore_origin.read_text(encoding='utf-8')).get('outputsRootIdentity')
            if expected_outputs is not None and outputs_root_identity(restored_outputs) != expected_outputs:
                raise ValueError('outputs directory identity changed')
        except (OSError, ValueError, AttributeError) as error:
            raise RuntimeControlError('恢复实例的产物目录与原记录不符，请恢复原 outputs 目录后重试。') from error
    if outputs_available:
        env.setdefault('SUPERMARKETING_OUTPUTS_DIR', str(restored_outputs))
    command = [node, str(cli), '--profile', 'web', '--patch', str(APP / 'dsh.patch.yml'),
               '--host', '127.0.0.1', '--port', str(args.dsh_port), '--no-open']
    budget = tool_budget_settings(env, runtime)
    migrate_tool_budget(env, runtime)
    env['DSH_MARKETING_MEDIA_KEY'] = os.urandom(32).hex()
    plugins = [work_copy_preset(APP), flow_clock_preset(APP),
               {'id': 'marketing-media-identity', 'name': (APP / 'dsh/media-identity.mjs').as_uri()},
               {'id': 'marketing-focused-skill', 'name': (APP / 'dsh/focused-skill.mjs').as_uri()}]
    env.pop(LEGACY_ENV, None)
    env[REQUESTED_ENV] = json.dumps(budget)
    plugins.extend(budget_entries(APP, budget))
    local_cli_plugin = APP / 'dsh/lib/local-cli.mjs'
    if local_cli_plugin.is_file():
        ensure_local_cli_profile(runtime, local_cli_plugin)
    ensure_timed_question_profile(runtime, REPO / 'packages/bundle/web-app/presets/standard.patch.yml')
    if plugins:
        patch = runtime / 'marketing-plugins.patch.json'
        patches = [{'insert': plugins}]
        if budget:
            # This is a required native entry. A failed independent gate must
            # never leave the Agent loop available without dispatch protection.
            patches.append({'id': 'agent-loop', 'inject': ['marketingBudgetGate']})
        patch.write_text(json.dumps(patches), encoding='utf-8')
        command[2:2] = ['--patch', str(patch)]
    if session_writer is not None:
        session_patch = runtime / "dsh-session-root.patch.json"
        stores = [{
            "id": "session-persistence-jsonl", "config": {"root": str(session_writer.root)},
        }]
        if attachment_writer is not None:
            stores.append({
                "id": "attachment-local", "config": {"attachmentDirectory": str(attachment_writer.root)},
            })
        session_patch.write_text(json.dumps(stores), encoding="utf-8")
        app_arguments = command.index("--host")
        command[app_arguments:app_arguments] = ["--patch", str(session_patch)]
    # POSIX children retain the lock after an uncatchable launcher exit.
    guards = tuple(owner.descriptor for owner in (session_writer, attachment_writer) if owner is not None)
    inherited = {"pass_fds": (writer.stream.fileno(), *guards)} if os.name != "nt" else {}
    dsh_env = dsh_child_environment(env)
    dsh = subprocess.Popen(command, cwd=REPO, env=dsh_env, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, start_new_session=os.name != 'nt',
                           **inherited)
    for owner in (session_writer, attachment_writer):
        if owner is not None:
            owner.track(dsh)
    ready = threading.Event()
    connection: list[tuple[str, str]] = []
    diagnostics: deque[str] = deque(maxlen=24)

    def read_runtime() -> None:
        assert dsh.stdout is not None
        for line in dsh.stdout:
            found = connection_from_line(line, args.dsh_port)
            if found and not connection:
                connection.append(found)
                ready.set()
            diagnostics.append(redact_log(line).rstrip())
        ready.set()

    reader = threading.Thread(target=read_runtime, daemon=True)
    reader.start()
    web: subprocess.Popen | None = None
    try:
        deadline = time.monotonic() + args.startup_timeout
        while not ready.wait(.1) and not stop.is_set() and time.monotonic() < deadline:
            pass
        if stop.is_set():
            return 0
        if not connection or dsh.poll() is not None:
            if budget:
                raise RuntimeError('DSH 启动失败，无法确认工具预算。请检查 dsh/tool-budget-gate.mjs 和本机 DSH 配置。' + RECOVERY)
            raise RuntimeError('DSH did not start successfully:\n' + '\n'.join(diagnostics))
        base_url, token = connection[0]
        web_env = {**env, 'SUPERMARKETING_DSH_URL': base_url,
                   'SUPERMARKETING_DSH_TOKEN': token, 'EASEL_PORT': str(args.port)}
        if budget:
            state = asyncio.run(budget_state(web_env, budget))
            if state == 'unsafe':
                raise RuntimeError('工具预算保护插件未挂载，已阻止此实例启动。' + RECOVERY)
            if state != 'active':
                print(RECOVERY, file=sys.stderr, flush=True)
        ark_credentials = runtime / 'ark-credentials'
        if (ark_credentials / 'ark_key').is_file():
            web_env.setdefault('CREDENTIALS_DIRECTORY', str(ark_credentials))
        web = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'web.app:app',
                                '--host', '127.0.0.1', '--port', str(args.port)],
                               cwd=APP, env=web_env, start_new_session=os.name != 'nt', **inherited)
        for owner in (session_writer, attachment_writer):
            if owner is not None:
                owner.track(web)
        deadline = time.monotonic() + args.startup_timeout
        opener = build_opener(ProxyHandler({}))
        while not stop.is_set() and web.poll() is None and dsh.poll() is None and time.monotonic() < deadline:
            try:
                with opener.open(f'http://127.0.0.1:{args.port}/api/status', timeout=2) as response:
                    if response.status == 200:
                        payload = json.load(response)
                        if (isinstance(payload, dict) and payload.get('runtime') == 'dsh'
                                and payload.get('gateway') is True):
                            break
            except (URLError, TimeoutError, ValueError):
                pass
            stop.wait(.1)
        else:
            if stop.is_set():
                return 0
            raise RuntimeError('SuperMarketing HTTP service did not become ready')
        if dsh.poll() is not None or web.poll() is not None:
            raise RuntimeError('A service exited while publishing startup readiness')
        control.publish(ready=True, dsh_url=base_url, dsh_token=token, tool_budget=budget,
                        web_url=f'http://127.0.0.1:{args.port}',
                        dsh_pid=dsh.pid, web_pid=web.pid, port=args.port, dsh_port=args.dsh_port,
                        media_bin=env.get('SUPERMARKETING_MEDIA_BIN'), node_bin=str(Path(node).resolve()))
        print(f'SuperMarketing: http://127.0.0.1:{args.port}', flush=True)
        while web.poll() is None and dsh.poll() is None and not stop.wait(.2):
            pass
        return 0 if stop.is_set() else ((web.returncode if web.returncode is not None else dsh.returncode) or 1)
    finally:
        try:
            control.publish(ready=False)
        finally:
            try:
                if web is not None:
                    stop_process(web)
            finally:
                stop_process(dsh)
                reader.join(timeout=2)


if __name__ == '__main__':
    raise SystemExit(main())
