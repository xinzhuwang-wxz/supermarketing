"""Conservative single-writer ownership for an explicitly shared DSH session root."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from uuid import uuid4

from .runtime_control import RuntimeControlError


WRITER_RECORD = ".supermarketing-session-writer.json"


def _configured_directory(variable, label):
    value = os.environ.get(variable)
    if value is None:
        return None
    root = Path(value).expanduser()
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        raise RuntimeControlError(f"共享 DSH {label}必须指向预先挂载的绝对目录。")
    return root


def configured_sessions():
    return _configured_directory("SUPERMARKETING_DSH_SESSION_DIR", "会话")


def new_local_workspace(runtime, operations, session_root):
    """Check before writer registration creates its first operations records."""
    if session_root is not None:
        return False
    if operations.is_symlink() or operations.is_mount():
        return False
    if operations.exists() and (not operations.is_dir() or any(operations.iterdir())):
        return False
    if not runtime.exists():
        return True
    if runtime.is_symlink() or runtime.is_mount():
        return False
    for entry in runtime.iterdir():
        if entry.is_symlink():
            return False
        # gateway start probes the lock and opens its log before spawning launch.py.
        if entry.name == "launcher.lock" and entry.is_file():
            continue
        if entry.name == "supermarketing.log" and entry.is_file() and not entry.stat().st_size:
            continue
        if entry.name in ("operations", "outputs") and entry.is_dir() and not entry.is_mount() and not any(entry.iterdir()):
            continue
        return False
    return True


def initialize_local_sessions(runtime):
    """Under the launcher lock, claim a new DSH home or fail without filling a pre-existing one."""
    home = runtime / "dsh"
    home.mkdir(mode=0o700)
    (home / "sessions").mkdir(mode=0o700)


def configured_attachments(session_root):
    root = _configured_directory("SUPERMARKETING_DSH_ATTACHMENT_DIR", "附件")
    if root is None:
        return None
    if session_root is None:
        raise RuntimeControlError("启用共享 DSH 附件时也须配置共享会话目录。")
    resolved, sessions = root.resolve(), session_root.resolve()
    if resolved.is_relative_to(sessions) or sessions.is_relative_to(resolved):
        raise RuntimeControlError("共享 DSH 附件和会话目录须分别配置，不能重叠。")
    return root


class SessionWriter:
    def __init__(self, root):
        self.root = root
        self.process = None

    def track(self, process):
        self.process = process

    def stopped(self):
        return self.process is None or self.process.poll() is not None


@contextmanager
def shared_session_writer(root, purpose):
    """Keep a durable record after an unverified shutdown; only the current holder may release."""
    if root is None:
        yield None
        return

    owner = uuid4().hex
    record = json.dumps({
        "owner": owner, "purpose": purpose,
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }, sort_keys=True).encode()
    pending = f".supermarketing-session-writer-{owner}.tmp"
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        descriptor = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(record)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(pending, WRITER_RECORD, src_dir_fd=directory, dst_dir_fd=directory,
                        follow_symlinks=False)
            except FileExistsError:
                raise RuntimeControlError("共享 DSH 会话已有写者。请先停止原实例并核对写者记录。") from None
            os.fsync(directory)
        finally:
            os.unlink(pending, dir_fd=directory)

        lease = SessionWriter(root)
        try:
            yield lease
        finally:
            if lease.stopped():
                try:
                    fd = os.open(WRITER_RECORD, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW,
                                 dir_fd=directory)
                except FileNotFoundError:
                    raise RuntimeControlError("共享 DSH 写者记录已改变，保留当前写权状态。") from None
                with os.fdopen(fd, "rb") as stream:
                    if stream.read(len(record) + 1) != record:
                        raise RuntimeControlError("共享 DSH 写者记录已改变，保留当前写权状态。")
                os.unlink(WRITER_RECORD, dir_fd=directory)
                os.fsync(directory)
    finally:
        os.close(directory)
