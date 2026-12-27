"""Local workbench selection, pagination and queue isolation."""

import sqlite3
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from easel import account_directory_page, work_run_queue
from easel.operating_accounts import AccountDirectory
from easel.package_examples import Example
from web import chat_editorial, chat_location


def test_repeated_text_is_scoped_to_selected_revision():
    draft = dict(id="draft", revision=1, body="Text\nText")
    selected = list(chat_location.paragraphs(draft))[1]["key"]
    events = [dict(event="token", data="原句：Text\n改为：Edited")]
    assert chat_editorial._suggestion(events, draft, selected) == ("body", "Text", "Edited", 5)
    draft["revision"] += 1
    with pytest.raises(HTTPException) as error:
        chat_location.paragraph(draft, selected)
    assert error.value.status_code == 409


@pytest.mark.parametrize("kind,selection,invalid", [
    ("image", "10:10:80:80", "10:10:95:80"),
    ("video", "100:200", "100:201"),
])
def test_selection_bounds(monkeypatch, kind, selection, invalid):
    key = kind[0] + ":1:" + "a" * 64
    monkeypatch.setattr(chat_location, "media_info", lambda *_: dict(
        kind=kind, key=key, path="local", durationMs=200))
    result = chat_location.evidence(None, None, {}, key + ":" + selection)
    assert result["kind"] == kind and "path" not in result
    with pytest.raises(HTTPException) as error:
        chat_location.evidence(None, None, {}, key + ":" + invalid)
    assert error.value.status_code == 422


@pytest.mark.parametrize("polarity", ["positive", "negative"])
def test_examples_require_only_one_position(polarity):
    fields = dict(step="example", kind="audio", polarity=polarity, purpose="Timing",
                  reason="Pause", assetId=uuid4(), accountId=uuid4(), assetVersion=1,
                  bindingGeneration=1, accessVersion="a" * 64, seconds=(1, 3))
    assert Example(**fields).seconds == (1, 3)
    with pytest.raises(ValidationError):
        Example(**fields, paragraph=1)


def test_directory_retains_viewer_and_redacts_other_page(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    directory = AccountDirectory(None)
    with directory.db() as db:
        for key in ("A", "B"):
            db.execute("INSERT INTO account(id,platform,name,revision,generation,subject) VALUES(?,?,?,1,1,?)",
                       (key, "wechat-oa", key, key))
    result = account_directory_page.page(directory, "A", {}, overview=False, limit=1, offset=1,
                                         query="", platform="", brand="", group="", binding="", exact_name="")
    assert result["total"] == 2
    assert result["current"]["subject"] == "A"
    assert result["accounts"][0]["accountId"] == "B"
    assert result["accounts"][0]["subject"] is None


def test_dequeue_requires_original_ticket():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    for sql in work_run_queue.SCHEMA:
        db.execute(sql)
    db.execute("""INSERT INTO work_run_queue(id,run,node,revision,generation,epoch,inputs,
               priority,entered,deadline,resource,scope)
               VALUES('ticket','run','node',1,1,1,'{}',0,1,'','image','account')""")
    store = SimpleNamespace(event=lambda *_: None)
    args = store, db, {"id": "run"}, {"key": "node"}
    data = dict(action="dequeue", expectedRevision=1, expectedEpoch=1)
    with pytest.raises(HTTPException):
        work_run_queue.command(*args, dict(data, ticketId="wrong"))
    assert work_run_queue.current(db, "run", "node")["id"] == "ticket"
    work_run_queue.command(*args, dict(data, ticketId="ticket"))
    assert work_run_queue.current(db, "run", "node") is None
    db.close()
