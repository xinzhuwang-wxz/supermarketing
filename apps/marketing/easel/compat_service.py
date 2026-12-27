"""Own the OpenClaw gateway and local adapter through private control records."""

from __future__ import annotations

import argparse
from http.client import HTTPConnection, HTTPException
import os
from pathlib import Path
import socket
import subprocess
import sys
from threading import Event
import time

from easel import runtime_control as control

ROOT = Path(__file__).resolve().parents[1]
Error = control.RuntimeControlError


def _directory(kind: str) -> Path:
    return control.runtime_directory(ROOT) / ("compat-" + kind)


def _identity(kind: str) -> Path:
    # Different projects and services cannot adopt each other's control file.
    return ROOT / "scripts" / "gateway.sh"


def _free(port: int) -> None:
    """Preflight only. The service must still acquire its own non-forcing bind."""
    if not 1 <= port <= 65535:
        raise Error("服务端口无效")
    try:
        with socket.socket() as sock:
            if os.name == "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", port))
    except OSError:
        raise Error(f"端口 {port} 被占用或不可用，未接管其他进程") from None


def _healthy(port: int, path: str) -> bool:
    connection = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        if not path:
            connection.connect()
            return True
        connection.request("GET", path)
        return connection.getresponse().status == 200
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def _adapter_port() -> int | None:
    path = ROOT / ".env"
    if not path.is_file() or os.name == "nt":
        return None
    enabled, port = False, "18791"
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("OPENAI_MAAS_API_KEY="):
            enabled = True
        elif line.startswith("OPENAI_MAAS_ADAPTER_PORT="):
            port = line.partition("=")[2].strip() or "18791"
    if not enabled:
        return None
    if not port.isdecimal() or len(port) > 5:
        raise Error("本地适配器端口配置无效")
    return int(port)


def _plan(kind: str, port: int):
    from easel.openclaw_cmd import openclaw_base_cmd

    commands = []
    adapter = _adapter_port()
    if adapter is not None:
        if adapter == port:
            raise Error("适配器与网关不能使用同一端口")
        commands.append((adapter, "/health", [
            sys.executable, str(ROOT / "scripts/openai_maas_adapter.py"),
            "--env-file", str(ROOT / ".env"), "--port", str(adapter),
        ]))
    commands.append((port, "/healthz", [
        *openclaw_base_cmd(), "--profile", "easel", "gateway", "run", "--allow-unconfigured", "--bind", "loopback",
    ]))
    return commands


def _serve(kind: str, port: int) -> None:
    directory = _directory(kind)
    stop = Event()
    with control.runtime_lock(directory):
        _free(port)
        commands = _plan(kind, port)
        for number, _, _ in commands:
            _free(number)
        environment = dict(os.environ)
        if kind == "gateway":
            from easel.gateway_questions import question_bridge_supported

            environment.update(EASEL_ROOT=str(ROOT), OPENCLAW_GATEWAY_PORT=str(port),
                               EASEL_ASKUSER_CARDS="1" if question_bridge_supported() else "0")
        children = []
        with control.RuntimeControl(directory, _identity(kind), stop) as owner:
            owner.publish(compat_port=port)
            try:
                for number, path, command in commands:
                    if stop.is_set():
                        return
                    _free(number)
                    child = subprocess.Popen(command, cwd=ROOT, env=environment, stdin=subprocess.DEVNULL)
                    children.append(child)
                    deadline = time.monotonic() + 60
                    while child.poll() is None and not _healthy(number, path):
                        if stop.wait(.25):
                            return
                        if time.monotonic() > deadline:
                            raise Error(f"端口 {number} 的服务未按时就绪")
                    if child.poll() is not None:
                        raise Error(f"端口 {number} 的服务已退出")
                owner.publish(compat_started=True)
                while not stop.wait(.4):
                    if any(child.poll() is not None for child in children):
                        raise Error("受管进程已退出")
            finally:
                # Only the supervisor has these original child handles. No PID
                # from a file, listener, command line or process table is used.
                for child in reversed(children):
                    if child.poll() is None:
                        child.terminate()
                for child in children:
                    child.wait()


def _owner(kind: str, port: int):
    directory, app = _directory(kind), _identity(kind)
    record = control.read_connection(directory, app)
    if not record:
        return None
    if (record.get("compat_port") != port or type(record.get("pid")) is not int
            or record["pid"] <= 0):
        raise Error("实例身份或端口与本次配置不同，请核对原运行记录")
    try:
        status = control.control_request(record, "status")
    except Error:
        # An abandoned record is replaceable only after the owner lock
        # has been released. The caller still checks for a port conflict.
        with control.runtime_lock(directory):
            return None
    if status.get("pid") != record["pid"] or status.get("run_id") != record["run_id"]:
        raise Error("无法验证原实例，已保留现有进程")
    return record


def _start(kind: str, port: int) -> None:
    record = _owner(kind, port)
    if record:
        if not record.get("compat_started"):
            raise Error("同一服务正在启动，请稍后检查")
        print(f"该实例已运行，端口 {port}")
        return
    _free(port)
    directory = _directory(kind)
    with control.runtime_lock(directory):
        pass  # Release before spawning. The child owns the lock for its lifetime.
    log = directory / "service.log"
    if log.is_symlink() or (log.exists() and (not log.is_file() or log.stat().st_nlink != 1)):
        raise Error("服务日志路径不安全")
    descriptor = os.open(log, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "ab") as stream:
        launcher = subprocess.Popen(
            [sys.executable, "-B", "-m", "easel.compat_service", kind, "serve", str(port)],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
            start_new_session=os.name != "nt",
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    deadline = time.monotonic() + 135
    while launcher.poll() is None and time.monotonic() < deadline:
        record = control.read_connection(directory, _identity(kind))
        if record and record["pid"] == launcher.pid and record.get("compat_started"):
            control.control_request(record, "status")
            print(f"已启动 {kind}，端口 {port}")
            return
        time.sleep(.2)
    raise Error(f"启动未确认，请查阅 {log}")


def manage(kind: str, action: str, port: int) -> None:
    if kind != "gateway":
        raise Error("未知服务")
    if action == "serve":
        _serve(kind, port)
    elif action == "log-path":
        print(_directory(kind) / "service.log")
    elif action == "start":
        _start(kind, port)
    else:
        record = _owner(kind, port)
        if action == "status":
            if not record:
                _free(port)
                raise Error(f"{kind} 未运行")
            if not record.get("compat_started"):
                raise Error(f"{kind} 启动中，请稍后检查")
            print(f"{kind} 运行中，端口 {port}")
            return
        if action not in ("stop", "restart"):
            raise Error("不支持的操作")
        if record:
            control.stop_runtime(_directory(kind), _identity(kind), expected_run_id=record["run_id"])
        _free(port)
        print(f"{kind} 已停止" if record else f"{kind} 未运行")
        if action == "restart":
            _start(kind, port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("gateway",))
    parser.add_argument("action", choices=("start", "stop", "restart", "status", "log-path", "serve"))
    parser.add_argument("port", type=int)
    args = parser.parse_args()
    try:
        manage(args.kind, args.action, args.port)
    except (Error, OSError, ValueError) as exc:
        parser.exit(1, f"[easel] {exc}\n")


if __name__ == "__main__":
    main()
