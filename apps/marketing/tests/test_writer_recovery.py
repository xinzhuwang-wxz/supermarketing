"""Local management of shared DSH writers after an interrupted launcher."""
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from easel.recovery import cli
from easel.runtime_control import RuntimeControlError
from easel.shared_sessions import WRITER_RECORD, inspect_writer, shared_session_writer


pytestmark = pytest.mark.skipif(os.name != "posix", reason="shared session stores use POSIX locks")


@pytest.mark.parametrize("store,purpose", [("sessions", "web"), ("attachments", "attachments")])
def test_retire_after_last_child_exits(tmp_path, monkeypatch, store, purpose, capsys):
    for name in ("sessions", "attachments"):
        directory = tmp_path / name
        directory.mkdir()
        monkeypatch.setenv(f"SUPERMARKETING_DSH_{name[:-1].upper()}_DIR", str(directory))
    root = tmp_path / store
    record = root / WRITER_RECORD
    with shared_session_writer(root, purpose) as lease:
        child = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.read()"],
            stdin=subprocess.PIPE, pass_fds=(lease.descriptor,),
        )
        lease.track(child)
        lease.track(SimpleNamespace(poll=lambda: 0))
        original = record.read_bytes()
    try:
        status = inspect_writer(store)
        assert status["state"] == "busy"
        with pytest.raises(RuntimeControlError, match="禁止接管"):
            inspect_writer(store, status["owner"])
    finally:
        child.communicate(timeout=10)
    assert inspect_writer(store)["state"] == "unlocked"
    with pytest.raises(RuntimeControlError, match="已变化"):
        inspect_writer(store, "0" * 32)
    assert record.read_bytes() == original
    assert cli(["writer", store, "--retire-stopped-owner", status["owner"]], tmp_path, None, None) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "retired"
    assert inspect_writer(store)["state"] == "free"
    assert next(root.glob("*.retired")).read_bytes() == original
    with shared_session_writer(root, purpose):
        assert inspect_writer(store)["owner"] != status["owner"]


def test_previous_writer_protocol_and_foreign_archives_stay_intact(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERMARKETING_DSH_SESSION_DIR", str(tmp_path))
    path = tmp_path / WRITER_RECORD
    owner = "a" * 32
    old = json.dumps({"owner": owner, "purpose": "web"})
    path.write_text(old)
    with pytest.raises(RuntimeControlError, match="此版本"):
        inspect_writer("sessions", owner)
    assert path.read_text() == old
    path.unlink()
    with shared_session_writer(tmp_path, "web") as lease:
        lease.track(SimpleNamespace(poll=lambda: None))
    owner = inspect_writer("sessions")["owner"]
    archive = tmp_path / f".supermarketing-session-writer-{owner}.retired"
    archive.write_text("previous")
    with pytest.raises(RuntimeControlError, match="冲突"):
        inspect_writer("sessions", owner)
    assert path.exists() and archive.read_text() == "previous"


def test_replaced_record_with_identical_bytes_stays_fenced(tmp_path):
    path = tmp_path / WRITER_RECORD
    with pytest.raises(RuntimeControlError, match="已改变"):
        with shared_session_writer(tmp_path, "web"):
            data = path.read_bytes()
            path.unlink()
            path.write_bytes(data)
    assert path.is_file()
