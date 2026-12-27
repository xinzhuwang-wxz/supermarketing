"""Offline checks of recorded chat proposals and concurrent artwork edits."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError

from easel import editorial_commands as commands
from easel import manuscript_edits as edits
from web import chat_editorial as chat
from web.editorial_desk import Desk, _apply


def test_preview_bound_to_grant_and_original_turn(monkeypatch, tmp_path):
    ref = dict(accountId="account", bindingGeneration=1, kind="manuscript",
               id="variant", reference="item", revision="1", operationId="",
               requestId="", status="draft", at="")
    variant = dict(id="variant", revision=1, title="Old", body="Text", platform="wechat-oa",
                   status="draft", requestOnly=False, scheduleId="")
    item = dict(id="item", variants=[variant])
    store = SimpleNamespace(media_lock=nullcontext, edit=lambda key: nullcontext(item))
    scope = dict(accountId="account", generation=1)
    web = SimpleNamespace(
        OUTPUTS_DIR=tmp_path, OPERATING_ACCOUNTS=SimpleNamespace(root=tmp_path),
        _job_owner=lambda *_: dict(objectRef=ref, discussionComplete=True),
        chat_generation=SimpleNamespace(session_object=lambda *_: ref),
        _read_job_events=lambda _: [
            dict(event="token", data="建议标题：New"),
            dict(event="done", data=dict(sessionKey="session")),
        ],
    )
    grant = dict(scope=scope, token="local", grantId="first")
    key = Desk(web)._lookup("item", "variant")
    monkeypatch.setattr(commands, "read_grants", lambda: {key: grant})
    monkeypatch.setattr(chat, "checked_scope", lambda *_: scope)
    monkeypatch.setattr(Desk, "_scope", lambda *_: scope)
    monkeypatch.setattr(Desk, "_store", lambda _: nullcontext(store))
    monkeypatch.setattr(Desk, "_change", lambda self, *args, **kw: _apply(*args, **kw))
    endpoint = next(route.endpoint for route in chat.routes(web).routes
                    if route.path == "/api/chat/editorial")

    def review(payload, request):
        response = Response()
        result = endpoint(payload, request, response)
        assert "no-store" in response.headers["Cache-Control"]
        return result

    req = chat.Review(sessionId="session", turnId="turn", objectRef=ref, confirmed=False)

    def confirmation():
        preview = review(req, None)
        assert preview["diff"] == dict(field="title", before="Old", after="New")
        return req.model_copy(update=dict(confirmed=True, preview=preview["preview"],
                                          requestId=preview["requestId"]))

    expired = confirmation()
    grant["grantId"] = "second"
    with pytest.raises(HTTPException) as caught:
        review(expired, None)
    assert caught.value.status_code == 409
    assert variant["title"] == "Old"
    confirmed = confirmation()
    result = review(confirmed, None)
    assert result["receipt"]["status"] == "applied"
    assert review(confirmed, None) == result
    assert variant["revision"] == 2 and variant["title"] == "New"
    scope["generation"] = 2
    with pytest.raises(HTTPException) as denied:
        review(confirmed, None)
    assert denied.value.status_code == 403


def test_separate_cover_and_body_edits_keep_credits_together():
    def version(cover, image):
        return dict(media=[cover, image], mediaHashes=[cover, image], coverMissing=None,
                    placements={image: 1}, captions={image: image}, imageEvidence=None,
                    visualReview=None)

    base = version("a", "b")
    current = version("c", "b")
    merged, issues = edits._merge_media(base, current, version("a", "d"))
    assert not issues and merged == version("c", "d")
    held, issues = edits._merge_media(base, current, version("e", "b"))
    assert issues == ["cover"] and held == current
    with pytest.raises(ValidationError):
        commands.Copy(baseRevision=1, requestId="edit", media=["e"])


@pytest.mark.parametrize("missing", ["legacy", "base", "current", "incoming", "body", "proposed", "reason", "mediaHashes"])
def test_incomplete_conflict_protects_review_and_rejects_resolution(missing):
    from copy import deepcopy
    from easel import manuscript_edits as edits
    from easel.manuscripts import Conflict, variant_by_id

    variant = dict(id="v", revision=1, title="Title", body="First", summary="Brief",
                   status="approved", reviewedAt="previous", media=[], mediaHashes=[])
    item = dict(id="item", variants=[variant])
    edits.record_revision(item, variant)
    copy = edits.get_edit_history(item, "v")["snapshots"]["1"]
    row = dict(status="open")
    if missing != "legacy":
        row.update(id="pending", baseRevision=1, currentRevision=1, reason="overlapping_text")
        for name in ("base", "current", "incoming", "proposed"):
            row[name] = edits._editorial_copy(copy, item)
        if missing in ("body", "mediaHashes"):
            del row["base"][missing]
        else:
            del row[missing]
    item["variantEdits"]["v"]["conflicts"]["pending"] = row
    before = deepcopy(item)
    assert edits.has_open_conflict(item, "v")
    with pytest.raises(Conflict, match="协作冲突"):
        variant_by_id(item, "v", 1)
    with pytest.raises(Conflict, match="冲突记录不完整"):
        edits.get_edit_history(item, "v")
    actor = dict(actor="editor", request_id="change", base_revision=1)
    with pytest.raises(Conflict, match="冲突记录不完整"):
        edits.apply_edit(item, "v", body="Changed", **actor)
    for decision in ("current", "incoming", "manual"):
        with pytest.raises(Conflict, match="冲突记录不完整"):
            edits.resolve_edit(item, "v", conflict_id="pending", decision=decision,
                               title="Title", body="Changed", **actor)
    assert item == before


@pytest.mark.parametrize("broken", ["legacy", "snapshot", "missing", "empty", "partial", "path"])
def test_incomplete_history_stops_media_cleanup_until_restored(tmp_path, monkeypatch, broken):
    from copy import deepcopy
    from easel.manuscripts import Conflict, Manuscripts

    store = Manuscripts(tmp_path)
    file = tmp_path / "candidate.png"
    file.write_bytes(b"candidate")
    plain = dict(title="Draft", body="Copy")
    row = dict(status="open", base=dict(plain, media=[]), current=dict(plain, media=[]),
               incoming=dict(plain, media=[file.name]))
    history = dict(snapshots={"1": dict(plain, media=[])}, conflicts={"pending": row})
    item = dict(title="Draft", variants=[], variantEdits={"v": history})
    monkeypatch.setattr(store, "list", lambda: [item])
    assert store.media_owner(file, []) == "Draft"
    saved = deepcopy(history)
    if broken == "legacy":
        history["conflicts"]["pending"] = {"status": "open"}
    elif broken == "snapshot":
        del history["snapshots"]["1"]["media"]
    elif broken == "missing":
        del row["incoming"]
    elif broken == "empty":
        row["incoming"] = {}
    elif broken == "partial":
        del row["incoming"]["media"]
    else:
        row["incoming"]["media"] = [None]
    with pytest.raises(Conflict, match="恢复"):
        store.media_owner(file, [])
    assert file.read_bytes() == b"candidate"
    item["variantEdits"]["v"] = saved
    assert store.media_owner(file, []) == "Draft"
    saved["conflicts"]["pending"] = dict(status="resolved", base=plain, current=plain, incoming=plain)
    assert store.media_owner(file, []) is None


def test_legacy_conflict_blocks_deleting_the_file_and_parent(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from easel.manuscripts import Manuscripts
    from web import app

    monkeypatch.setattr(app, "OUTPUTS_DIR", tmp_path)
    monkeypatch.setattr(app, "SCHEDULE_FILE", tmp_path / "_schedule.json")
    monkeypatch.setattr(app, "_require_restored_outputs", lambda: None)
    file = tmp_path / "project" / "photo.png"
    file.parent.mkdir()
    file.write_bytes(b"photo")
    history = dict(snapshots={"1": dict(media=[])}, conflicts={"old": dict(status="open")})
    item = dict(title="Draft", variants=[], variantEdits={"v": history})
    monkeypatch.setattr(Manuscripts, "list", lambda self: [item])
    url = "http://localhost:7860"
    client = TestClient(app.app, base_url=url, headers={"Origin": url})
    for path in ("project/photo.png", "project"):
        response = client.delete("/api/output/" + path)
        assert response.status_code == 503 and "已保留" in response.json()["detail"]
        assert file.read_bytes() == b"photo"
