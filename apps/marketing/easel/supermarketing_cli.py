"""Local workbench commands and lifecycle management for the DSH runtime."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time

from . import runtime_control as runtime
from .python_support import repair_hint, supported

APP = Path(__file__).resolve().parents[1]


@contextmanager
def _environment(values):
    previous = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def gateway(argv, app: Path = APP) -> int:
    parser = argparse.ArgumentParser(prog='supermarketing gateway')
    parser.add_argument('action', choices=['start', 'stop', 'restart', 'status', 'logs'], default='status', nargs='?')
    parser.add_argument('--port', type=int)
    parser.add_argument('--dsh-port', type=int)
    parser.add_argument('--startup-timeout', type=float, default=120)
    parser.add_argument('--shutdown-timeout', type=float, default=40)
    parser.add_argument('--lines', type=int, default=80)
    parser.add_argument('--follow', '-f', action='store_true', help='持续读取新写入的网关日志')
    args = parser.parse_args(argv)
    if not all(math.isfinite(t) and t > 0 for t in (args.startup_timeout, args.shutdown_timeout)) or not 0 < args.lines <= 10000:
        parser.error('timeouts and line count must be positive; at most 10000 lines')
    if args.follow and args.action != 'logs':
        parser.error('--follow requires logs')
    directory = runtime.runtime_directory(app)
    if args.action == 'logs':
        path = directory / 'supermarketing.log'
        if not path.exists():
            print('暂无 SuperMarketing 运行日志')
            return 0
        if path.is_symlink():
            raise runtime.RuntimeControlError('运行日志不能是符号链接')
        with path.open('rb') as stream:
            log_limit = 262144
            offset = max(0, os.fstat(stream.fileno()).st_size - log_limit)
            stream.seek(offset)
            starts_midline = False
            if offset:
                stream.seek(offset - 1)
                starts_midline = stream.read(1) != b'\n'
            initial = stream.read(log_limit)
            discard_line = False
            if starts_midline:
                # The bounded snapshot may start in the middle of a secret.
                _, separator, initial = initial.partition(b'\n')
                discard_line = not separator
            if not args.follow:
                text = initial.decode('utf-8', errors='replace')
                print(runtime.redact_log('\n'.join(text.splitlines()[-args.lines:])))
                return 0
            complete, separator, pending = initial.rpartition(b'\n')
            if separator:
                text = complete.decode('utf-8', errors='replace')
                print(runtime.redact_log('\n'.join(text.splitlines()[-args.lines:])), flush=True)
            try:
                while True:
                    chunk = stream.readline(log_limit + 1)
                    if len(pending) + len(chunk) > log_limit:
                        pending = b''
                        discard_line = True
                    if not discard_line:
                        pending += chunk
                    if chunk.endswith(b'\n'):
                        if pending:
                            text = pending.decode('utf-8', errors='replace')
                            print(runtime.redact_log(text), end='', flush=True)
                        discard_line = False
                        pending = b''
                    elif not chunk:
                        time.sleep(0.1)
            except KeyboardInterrupt:
                return 130
        return 0
    if args.action == 'status':
        record = runtime.read_connection(directory, app)
        if record is None:
            print('SuperMarketing 未运行')
            return 1
        state = runtime.control_request(record, 'status')
        print(json.dumps({'running': True, 'ready': state['ready'], 'pid': state['pid'],
                          'url': state.get('web_url')}, ensure_ascii=False))
        return 0 if state['ready'] else 1
    old = runtime.read_connection(directory, app) if args.action == 'restart' else None
    port = args.port if args.port is not None else (old or {}).get('port', 7860)
    dsh_port = args.dsh_port if args.dsh_port is not None else (old or {}).get('dsh_port', 7861)
    if type(port) is not int or type(dsh_port) is not int or not 0 < port < 65536 or not 0 < dsh_port < 65536 or port == dsh_port:
        parser.error('ports must be distinct and within 1..65535')
    if args.action in ('stop', 'restart'):
        stopped = runtime.stop_runtime(directory, app, args.shutdown_timeout)
        if args.action == 'stop':
            print('SuperMarketing 已停止' if stopped else 'SuperMarketing 未运行')
            return 0
    launch_env = {}
    for variable, field in (('SUPERMARKETING_NODE', 'node_bin'), ('SUPERMARKETING_MEDIA_BIN', 'media_bin')):
        if not os.environ.get(variable) and (old or {}).get(field):
            launch_env[variable] = old[field]
    with _environment(launch_env):
        record = runtime.start_runtime(directory, app, port, dsh_port, args.startup_timeout)
    print('SuperMarketing: ' + record['web_url'])
    return 0


def main(argv: list[str] | None = None) -> int:
    values = list(sys.argv[1:] if argv is None else argv)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--runtime-dir')
    options, values = common.parse_known_args(values)
    env = {'EASEL_AGENT_RUNTIME': os.environ.get('EASEL_AGENT_RUNTIME', 'dsh'),
           'EASEL_ROOT': str(APP), 'SUPERMARKETING_ROOT': str(APP),
           'SUPERMARKETING_PRODUCT_NAME': 'SuperMarketing'}
    if options.runtime_dir:
        env['SUPERMARKETING_RUNTIME_DIR'] = str(Path(options.runtime_dir).expanduser().resolve())
    try:
        with _environment(env):
            if values and values[0] == 'recovery':
                from .operating_accounts import AccountDirectory
                from .recovery import cli
                from .recovery_fence import CONTROL

                directory = runtime.runtime_directory(APP)
                operations = AccountDirectory(APP).root
                runtime_outputs = directory / "outputs"
                configured_outputs = os.environ.get("SUPERMARKETING_OUTPUTS_DIR")
                if (directory / "operations" / CONTROL / "restore-origin.json").is_file():
                    if values[1:2] == ["snapshot"]:
                        for name, expected in (
                            ("SUPERMARKETING_OPERATIONS_DIR", directory / "operations"),
                            ("SUPERMARKETING_OUTPUTS_DIR", runtime_outputs),
                        ):
                            configured = os.environ.get(name)
                            if configured and Path(configured).expanduser().resolve() != expected.resolve():
                                raise runtime.RuntimeControlError(f"恢复实例必须使用其独立目录，请清除 {name}")
                    operations = directory / "operations"
                    outputs = runtime_outputs
                elif configured_outputs:
                    outputs = Path(configured_outputs).expanduser()
                else:
                    app_outputs = APP / "outputs"
                    outputs = runtime_outputs if runtime_outputs.is_dir() else app_outputs
                    if not outputs.exists():
                        outputs = None
                return cli(values[1:], directory, operations, outputs)
            if values and values[0] == 'gateway':
                return gateway(values[1:])
            if values and values[0] == 'web':
                command = [sys.executable, str(APP / 'launch.py'), *values[1:]]
                if os.name != 'nt':
                    # Let the foreground launcher own the console PID and its shutdown signals.
                    os.chdir(APP)
                    os.execv(sys.executable, command)
                result = subprocess.run(command, cwd=APP)
                return result.returncode
            option_args = values[:values.index('--')] if '--' in values else values
            help_requested = '-h' in option_args or '--help' in option_args
            if values[:1] == ['doctor'] and not help_requested and not supported(sys.version_info):
                print(repair_hint(sys.version_info), file=sys.stderr)
                return 1
            if (values and values[0] in ('chat', 'ping', 'skill', 'doctor')
                    and env['EASEL_AGENT_RUNTIME'] == 'dsh' and not help_requested):
                explicit = (os.environ.get('SUPERMARKETING_DSH_URL'), os.environ.get('SUPERMARKETING_DSH_TOKEN'))
                if any(explicit) and not all(explicit):
                    raise runtime.RuntimeControlError('DSH 显式连接需要同时提供 URL 和 TOKEN')
                if not all(explicit):
                    try:
                        record = runtime.discover_connection(app=APP)
                    except runtime.RuntimeControlError:
                        if values[0] != 'doctor':
                            raise
                    else:
                        env.update(SUPERMARKETING_DSH_URL=record['dsh_url'],
                                   SUPERMARKETING_DSH_TOKEN=record['dsh_token'])
                        if record.get('tool_budget'):
                            from .tool_budget_config import REQUESTED_ENV, validate_tool_budget
                            env[REQUESTED_ENV] = json.dumps(validate_tool_budget(record['tool_budget']))
                        for variable, field in (('SUPERMARKETING_NODE', 'node_bin'), ('SUPERMARKETING_MEDIA_BIN', 'media_bin')):
                            if not os.environ.get(variable) and record.get(field):
                                env[variable] = record[field]
            selected = runtime.execution_environment({**os.environ, **env})
            with _environment({key: selected[key] for key in ('PATH', 'SUPERMARKETING_MEDIA_BIN') if key in selected} | env):
                from .cli import main as legacy_main
                return legacy_main(values, prog='supermarketing')
    except runtime.RuntimeControlError as error:
        print(str(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    raise SystemExit(main())
