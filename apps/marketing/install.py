"""Install the project-owned runtime, backend, frontend and browser dependencies."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from easel.python_support import repair_hint, supported

APP = Path(__file__).resolve().parent
ROOT = APP.parents[1]


def execute(command: list[str], directory: Path, environment: dict[str, str]) -> None:
    subprocess.run(command, cwd=directory, env=environment, check=True)


def build_host(pnpm: list[str], env: dict[str, str]) -> None:
    """Keep the TypeScript build's local IPC socket within the OS path limit."""
    def build(settings: dict[str, str]) -> None:
        execute(pnpm + ['install', '--frozen-lockfile'], ROOT, settings)
        execute(pnpm + ['run', 'build'], ROOT, settings)
        execute(pnpm + ['--filter', '@supermarketing/app', 'build:dsh'], ROOT, settings)

    if sys.platform in ('darwin', 'linux') and len(os.fsencode(tempfile.gettempdir())) > 72:
        with tempfile.TemporaryDirectory(prefix='sm-', dir='/tmp') as short:
            build({**env, 'TMPDIR': short, 'TMP': short, 'TEMP': short})
    else:
        build(env)


def install(*, check: bool = False, browser: bool = True) -> int:
    if not supported(sys.version_info):
        raise RuntimeError(repair_hint(sys.version_info))
    venv = APP / '.venv'
    python = venv / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if python.is_file() and not python.samefile(sys.executable):
        # The pip fallback reuses this environment even when the caller selects another interpreter.
        hint = 'Move apps/marketing/.venv aside and recreate it with Python 3.12.'
        try:
            probe = subprocess.run(
                [str(python), '-I', '-B', '-S', '-c', 'import sys; print(*sys.version_info[:3])'],
                check=True, capture_output=True, text=True, timeout=10,
            )
            version = tuple(map(int, probe.stdout.split()))
            if len(version) != 3:
                raise ValueError
        except (OSError, ValueError, subprocess.SubprocessError):
            raise RuntimeError('Cannot verify the existing Python environment. ' + hint) from None
        if not supported(version):
            raise RuntimeError('Unsupported existing virtual environment. ' + hint + ' ' + repair_hint(version))
    node = os.environ.get('SUPERMARKETING_NODE') or shutil.which('node')
    if not node:
        raise RuntimeError('Node.js 24.9 or newer is required')
    version = subprocess.check_output([node, '--version'], text=True).strip().lstrip('v')
    if tuple(int(part) for part in version.split('.')[:2]) < (24, 9):
        raise RuntimeError('Node.js 24.9 or newer is required')
    if sys.platform in ('darwin', 'linux'):
        executable = subprocess.check_output([node, '-p', 'process.execPath'], text=True).strip()
        headers = Path(executable).parent.parent / 'include' / 'node'
        if not (headers / 'node_api.h').is_file():
            raise RuntimeError(
                f'Node-API headers missing at {headers}; set SUPERMARKETING_NODE to a '
                'Node.js installation with development headers')
    environment = dict(os.environ)
    environment['PATH'] = str(Path(node).resolve().parent) + os.pathsep + environment.get('PATH', '')
    npm = shutil.which('npm', path=environment['PATH'])
    npx = shutil.which('npx', path=environment['PATH'])
    if not npm or not npx:
        raise RuntimeError('npm and npx must be installed with Node.js')
    def npm_command(executable: str, cli: str) -> list[str]:
        path = Path(executable)
        if path.suffix.lower() in ('.cmd', '.bat'):
            script = path.parent / 'node_modules/npm/bin' / cli
        else:
            script = path.resolve()
        return [node, str(script)] if script.suffix == '.js' else [executable]
    manager = json.loads((ROOT / 'package.json').read_text())['packageManager']
    pnpm = npm_command(npx, 'npx-cli.js') + ['--yes', '--package=' + manager, 'pnpm']
    installed_pnpm = shutil.which('pnpm', path=environment['PATH'])
    if installed_pnpm and os.name != 'nt':
        try:
            installed_version = subprocess.check_output(
                [installed_pnpm, '--version'], env=environment, text=True, timeout=15).strip()
            if installed_version == manager.split('@', 1)[1]:
                pnpm = [installed_pnpm]
        except (OSError, subprocess.SubprocessError):
            pass
    if check:
        print(json.dumps({'python': sys.version.split()[0], 'node': version,
                          'package_manager': manager, 'root': str(ROOT)}))
        return 0
    if not (ROOT / '.git').exists():
        # Never discover or modify a parent checkout while installing unpacked sources.
        for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE'):
            environment.pop(key, None)
        ceiling = environment.get('GIT_CEILING_DIRECTORIES')
        environment['GIT_CEILING_DIRECTORIES'] = str(ROOT.parent) + (os.pathsep + ceiling if ceiling else '')
    build_host(pnpm, environment)
    uv = shutil.which('uv')
    if uv:
        execute([uv, 'venv', '--allow-existing', '--python', sys.executable, str(venv)], ROOT, environment)
        pip = [uv, 'pip', 'install', '--python', str(python)]
    else:
        if not python.is_file():
            execute([sys.executable, '-m', 'venv', str(venv)], ROOT, environment)
        pip = [str(python), '-m', 'pip', 'install']
    execute(pip + ['-r', str(APP / 'requirements-lock.txt')], ROOT, environment)
    execute(pip + ['--no-deps', '-e', str(APP)], ROOT, environment)
    execute(npm_command(npm, 'npm-cli.js') + ['ci', '--workspaces=false'], APP / 'web/frontend', environment)
    execute(npm_command(npm, 'npm-cli.js') + ['run', 'build'], APP / 'web/frontend', environment)
    if browser:
        execute([str(python), '-m', 'playwright', 'install', 'chromium'], APP, environment)
    print('SuperMarketing installed. Start with ' + str(python.parent / 'supermarketing') + ' web')
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--skip-browser', action='store_true')
    args = parser.parse_args()
    try:
        return install(check=args.check, browser=not args.skip_browser)
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
