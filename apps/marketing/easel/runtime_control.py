"""Project-local discovery and authenticated control of the owned launcher.

PIDs are diagnostic only. Stop requests go to a nonce-authenticated loopback
endpoint; the launcher releases its own Popen handles, never a PID read from disk.
"""
from __future__ import annotations

from contextlib import contextmanager
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import URLError, HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

APP = Path(__file__).resolve().parents[1]


class RuntimeControlError(Exception):
    """An actionable failure which contains no connection credentials."""


def runtime_directory(app: Path = APP) -> Path:
    value = os.environ.get('SUPERMARKETING_RUNTIME_DIR')
    return Path(value).expanduser().resolve() if value else app.resolve().parents[1] / '.supermarketing'


def media_environment(environment: dict[str, str]) -> dict[str, str]:
    """Select a verified media tool directory without changing the parent PATH."""
    env = dict(environment)
    selected = env.get('SUPERMARKETING_MEDIA_BIN')
    if not selected and sys.platform == 'darwin':
        for candidate in ('/opt/homebrew/opt/ffmpeg-full/bin', '/usr/local/opt/ffmpeg-full/bin'):
            if all(os.access(Path(candidate) / name, os.X_OK) for name in ('ffmpeg', 'ffprobe')):
                selected = candidate
                break
    if selected:
        directory = Path(selected).expanduser().resolve()
        suffix = '.exe' if os.name == 'nt' else ''
        if not directory.is_dir() or not all(os.access(directory / (name + suffix), os.X_OK)
                                             for name in ('ffmpeg', 'ffprobe')):
            raise RuntimeControlError('SUPERMARKETING_MEDIA_BIN 必须包含可执行的 ffmpeg 和 ffprobe')
        env['SUPERMARKETING_MEDIA_BIN'] = str(directory)
        paths = env.get('PATH', '').split(os.pathsep)
        env['PATH'] = os.pathsep.join([str(directory), *(path for path in paths if path != str(directory))])
    return env


def execution_environment(environment: dict[str, str]) -> dict[str, str]:
    """Make this interpreter's scripts and selected media tools visible to children."""
    env = dict(environment)
    python_bin = str(Path(sys.executable).parent)
    env['PATH'] = os.pathsep.join([python_bin, *(part for part in env.get('PATH', '').split(os.pathsep)
                                               if part != python_bin)])
    return media_environment(env)


def _private_directory(directory: Path) -> None:
    if directory.is_symlink():
        raise RuntimeControlError('运行状态目录不能是符号链接')
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)


@contextmanager
def runtime_lock(directory: Path):
    """Hold one kernel-owned lock for this project's launcher lifetime."""
    _private_directory(directory)
    path = directory / 'launcher.lock'
    if path.is_symlink():
        raise RuntimeControlError('运行锁不能是符号链接')
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    stream = os.fdopen(descriptor, 'r+b')
    locked = False
    try:
        if os.name == 'nt':
            import msvcrt
            if path.stat().st_size == 0:
                stream.write(b'\0')
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        locked = True
        yield
    except OSError as error:
        if not locked:
            raise RuntimeControlError('此项目已有运行实例或正在启动；请先使用 gateway status/stop') from error
        raise
    finally:
        if locked:
            if os.name == 'nt':
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


def write_connection(directory: Path, record: dict) -> None:
    _private_directory(directory)
    fd, name = tempfile.mkstemp(prefix='connection-', suffix='.tmp', dir=directory)
    path = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(record, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        path.replace(directory / 'connection.json')
    finally:
        path.unlink(missing_ok=True)


def _local_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value)
        return (url.scheme == 'http' and ipaddress.ip_address(url.hostname or '').is_loopback
                and url.port is not None and 0 < url.port < 65536
                and not url.username and not url.password and not url.query
                and not url.fragment and url.path in ('', '/'))
    except ValueError:
        return False


def read_connection(directory: Path, app: Path = APP) -> dict | None:
    path = directory / 'connection.json'
    if not path.exists():
        return None
    try:
        if path.is_symlink() or path.stat().st_size > 65536:
            raise ValueError
        record = json.loads(path.read_text(encoding='utf-8'))
        if (not isinstance(record, dict) or record.get('version') != 1
                or record.get('app_root') != str(app.resolve())
                or not _local_url(record.get('control_url'))
                or not isinstance(record.get('run_id'), str) or not record['run_id']
                or not isinstance(record.get('control_token'), str) or not record['control_token']
                or not isinstance(record.get('ready'), bool)):
            raise ValueError
        if record['ready'] and (not _local_url(record.get('dsh_url'))
                or not _local_url(record.get('web_url'))
                or not isinstance(record.get('dsh_token'), str) or not record['dsh_token']):
            raise ValueError
        return record
    except (OSError, ValueError, TypeError):
        raise RuntimeControlError('运行状态文件损坏或不属于此项目；不会按其中的 PID 停止进程') from None


def clear_connection(directory: Path, run_id: str, app: Path = APP) -> None:
    record = read_connection(directory, app)
    if record is not None and record['run_id'] == run_id:
        (directory / 'connection.json').unlink(missing_ok=True)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, _req, _fp, _code, _msg, _headers, _newurl):
        return None


def control_request(record: dict, action: str, timeout: float = 2) -> dict:
    """Verify a live instance identity before accepting its control reply."""
    if action not in ('status', 'stop') or not _local_url(record.get('control_url')):
        raise RuntimeControlError('无效的本机运行控制地址')
    request = Request(record['control_url'] + '/' + action,
        data=b'' if action == 'stop' else None,
        headers={'Authorization': 'Bearer ' + record['control_token'],
                 'X-SuperMarketing-Run': record['run_id']})
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=timeout) as response:
            data = json.loads(response.read(65537))
        if not isinstance(data, dict) or data.get('run_id') != record['run_id']:
            raise ValueError
        return data
    except (URLError, HTTPError, OSError, ValueError, KeyError):
        raise RuntimeControlError('无法验证运行实例；它可能已经退出，未向任何 PID 发送信号') from None


def discover_connection(directory: Path | None = None, app: Path = APP) -> dict:
    record = read_connection(directory or runtime_directory(app), app)
    if record is None:
        raise RuntimeControlError('DSH 尚未启动；请运行 supermarketing gateway start 或 supermarketing web')
    status = control_request(record, 'status')
    if not status.get('ready') or not record['ready']:
        raise RuntimeControlError('SuperMarketing 正在启动，请稍后重试')
    return record


class RuntimeControl:
    """A private control listener whose stop action only sets the owner's event."""

    def __init__(self, directory: Path, app: Path, stop: threading.Event):
        self.directory, self.app, self.stop = directory, app.resolve(), stop
        self.record = {'version': 1, 'app_root': str(self.app), 'run_id': secrets.token_hex(16),
                       'control_token': secrets.token_urlsafe(32), 'pid': os.getpid(), 'ready': False}
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(2)

            def log_message(self, *_):
                pass  # Control credentials and request lines are not application logs.

            def handle_control(self, stop_requested=False):
                authorized = (hmac.compare_digest(self.headers.get('Authorization', ''),
                    'Bearer ' + owner.record['control_token']) and hmac.compare_digest(
                    self.headers.get('X-SuperMarketing-Run', ''), owner.record['run_id']))
                if (not authorized or self.headers.get('Transfer-Encoding')
                        or self.headers.get('Content-Length', '0') != '0'):
                    self.send_error(403)
                    return
                expected = '/stop' if stop_requested else '/status'
                if self.path != expected:
                    self.send_error(404)
                    return
                body = json.dumps({key: owner.record.get(key)
                    for key in ('run_id', 'pid', 'ready', 'web_url')}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                if stop_requested:
                    owner.stop.set()

            def do_GET(self):
                self.handle_control()

            def do_POST(self):
                self.handle_control(True)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.record['control_url'] = f'http://127.0.0.1:{self.server.server_port}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        try:
            write_connection(self.directory, self.record)
        except BaseException:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=3)
            raise
        return self

    def publish(self, **values):
        self.record.update(values)
        write_connection(self.directory, self.record)

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        clear_connection(self.directory, self.record['run_id'], self.app)


def redact_log(text: str) -> str:
    return re.sub(r'([?&]token=)[^\s&]+', r'\1<redacted>', text)


def stop_runtime(directory: Path, app: Path = APP, timeout: float = 40, *,
                 expected_run_id: str | None = None) -> bool:
    record = read_connection(directory, app)
    if expected_run_id is not None and (record is None or record['run_id'] != expected_run_id):
        raise RuntimeControlError('原运行实例已更换，已取消延迟重启请求')
    if record is None:
        return False
    try:
        control_request(record, 'stop')
    except RuntimeControlError:
        if expected_run_id is not None:
            raise
        # A stale record can be removed only while no launcher holds its lock.
        with runtime_lock(directory):
            clear_connection(directory, record['run_id'], app)
        return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = read_connection(directory, app)
        if current is None or current['run_id'] != record['run_id']:
            return True
        time.sleep(.1)
    raise RuntimeControlError('运行实例未在期限内完成关闭；保留状态供诊断，未强杀任何磁盘 PID')


def start_runtime(directory: Path, app: Path = APP, port: int = 7860, dsh_port: int = 7861,
                  timeout: float = 120) -> dict:
    _private_directory(directory)
    try:
        existing = discover_connection(directory, app)
    except RuntimeControlError:
        existing = None
    if existing is not None:
        return existing
    # Also prevents treating a corrupt live instance as permission to launch over it.
    with runtime_lock(directory):
        pass
    log_path = directory / 'supermarketing.log'
    if log_path.is_symlink():
        raise RuntimeControlError('运行日志不能是符号链接')
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, 'ab') as log:
        child = subprocess.Popen([sys.executable, str(app / 'launch.py'), '--port', str(port),
            '--dsh-port', str(dsh_port), '--startup-timeout', str(timeout), '--runtime-dir', str(directory)],
            cwd=app, env={**os.environ, 'SUPERMARKETING_RUNTIME_DIR': str(directory)},
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=os.name != 'nt')
    deadline = time.monotonic() + timeout
    while child.poll() is None and time.monotonic() < deadline:
        try:
            record = discover_connection(directory, app)
            if record['pid'] == child.pid:
                return record
        except RuntimeControlError:
            pass
        time.sleep(.1)
    # This handle belongs to this start call; no PID from the state file is trusted.
    if child.poll() is None:
        try:
            try:
                record = read_connection(directory, app)
                if record and record['pid'] == child.pid:
                    control_request(record, 'stop')
                else:
                    child.terminate()
            except RuntimeControlError:
                # The launcher may already be closing its control listener.
                # Wait for it to finish removing the record and reaping children.
                pass
            child.wait(timeout=40)
        except subprocess.TimeoutExpired:
            raise RuntimeControlError('启动超时，运行实例尚未确认停止；请查看 gateway status/logs') from None
    raise RuntimeControlError('SuperMarketing 启动失败或超时；请查看 supermarketing gateway logs')


def spawn_web_restart(directory: Path, record: dict, app: Path = APP) -> subprocess.Popen:
    """Start an independent helper with the already authorized launcher generation."""
    log_path = directory / 'supermarketing.log'
    if log_path.is_symlink():
        raise RuntimeControlError('运行日志不能是符号链接')
    descriptor = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    env = dict(os.environ)
    for key in ('SUPERMARKETING_DSH_URL', 'SUPERMARKETING_DSH_TOKEN', 'EASEL_PORT', 'DSH_HOME', 'DSH_AGENTS_HOME'):
        env.pop(key, None)
    with os.fdopen(descriptor, 'ab') as log:
        return subprocess.Popen([sys.executable, '-m', 'easel.runtime_control',
            str(directory), record['run_id']], cwd=app, env=env, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, start_new_session=os.name != 'nt',
            **({'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {}))


def _restart_web_runtime(directory: Path, run_id: str, app: Path = APP) -> None:
    record = discover_connection(directory, app)
    if record['run_id'] != run_id:
        raise RuntimeControlError('原运行实例已更换，已取消延迟重启请求')
    port, dsh_port = record.get('port'), record.get('dsh_port')
    if (type(port) is not int or type(dsh_port) is not int or port == dsh_port
            or not 0 < port < 65536 or not 0 < dsh_port < 65536):
        raise RuntimeControlError('原运行实例端口无效，未停止服务')
    for variable, field in (('SUPERMARKETING_NODE', 'node_bin'), ('SUPERMARKETING_MEDIA_BIN', 'media_bin')):
        if isinstance(record.get(field), str) and record[field]:
            os.environ[variable] = record[field]
    stop_runtime(directory, app, expected_run_id=run_id)
    result = start_runtime(directory, app, port, dsh_port)
    print('Web 网关重启完成：' + result['web_url'], flush=True)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3:
            raise RuntimeControlError('无效的 Web 网关重启请求')
        _restart_web_runtime(Path(sys.argv[1]), sys.argv[2])
    except RuntimeControlError as error:
        print('Web 网关重启失败：' + str(error), file=sys.stderr, flush=True)
        raise SystemExit(1) from None
    except OSError:
        print('Web 网关重启失败，请检查运行目录和进程启动权限', file=sys.stderr, flush=True)
        raise SystemExit(1) from None
