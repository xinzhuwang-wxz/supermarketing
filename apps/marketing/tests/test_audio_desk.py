import base64
import json
from uuid import uuid4
from zipfile import ZipFile

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import numpy as np
import pytest

from easel import audio_desk, media_tasks, operating_accounts_api


def test_dialogue_versions_recovery_and_access(tmp_path):
    root = tmp_path / "outputs"
    path = "project/record.wav"
    source = root / path
    source.parent.mkdir(parents=True)
    source.write_bytes(audio_desk.wav(np.full(48000, 32767, dtype="<i2")))
    audio_desk.verify_import(source)
    store = media_tasks.MediaTasks(tmp_path, root, tmp_path / "operations")
    app = FastAPI()
    app.include_router(operating_accounts_api.routes(store.accounts, lambda: {}))
    app.include_router(media_tasks.routes(store, dict))
    a, b = TestClient(app), TestClient(app)
    for client, name in ((b, "other"), (a, "editor")):
        user = store.accounts.command(
            str(uuid4()), dict(action="create", platform="x", displayName=name), {"x"}
        )["accountId"]
        assert client.post(f"/api/operating-accounts/{user}/select").is_success
    url = "/api/media-tasks/production/dialogue"
    params = dict(path=path, version=audio_desk.revision(source, path))
    original = (
        "1\n00:00:00,000 --> 00:00:01,000\nA\n\n2\n00:00:01,000 --> 00:00:02,000\nB\n"
    )
    cues = audio_desk.parse(original)

    def track(v):
        return (
            "data:audio/wav;base64,"
            + base64.b64encode(audio_desk.wav(np.full(24000, v, dtype="<i2"))).decode()
        )

    cues[0].update(text="A2", voice=track(1000))
    cues[1].update(voice=track(2000))
    job = dict(
        operation="dialogue",
        workspaceScope=user + "_0",
        path=path,
        revision=params["version"],
        commandId=str(uuid4()),
        original=original,
        cues=cues,
    )
    assert b.post(url, json=job).status_code == 409
    result = a.post(url, json=job)
    assert result.is_success, result.text
    assert result.json() == a.post(url, json=job).json()
    state = a.get(url, params=params).json()
    assert state["source"]["full"] == 48000 and state["mix"]["full"] == 0
    assert b.get(url, params=params).json() is None
    assert (
        b.get(url, params={**params, "key": state["id"], "part": "mix"}).status_code
        == 409
    )
    assert a.post(url, json={**job, "commandId": str(uuid4())}).status_code == 409
    old = ZipFile(root / state["output"])
    assert old.read("original.srt").decode() == original
    assert b"A2" in old.read("revised.srt")
    cues[0]["voice"] = track(3000)
    cues[1]["voice"] = state["cues"][1]["voice"]
    job.update(commandId=str(uuid4()), parent=state["id"])
    assert a.post(url, json={**job, "reviewer": "test"}).status_code == 422
    assert a.post(url, json=job).is_success
    latest = a.get(url, params=params).json()
    archive = ZipFile(root / latest["output"])
    chunk = a.get(
        url,
        params={**params, "key": latest["id"], "part": "mix"},
        headers={"Range": "bytes=48044-"},
    )
    assert chunk.status_code == 206
    assert chunk.content == archive.read("mix.wav")[48044:]
    assert json.loads(archive.read("manifest.json"))["redo"] == [1]
    assert archive.read("mix.wav")[48044:] == old.read("mix.wav")[48044:]
    assert archive.read("mix.wav") != old.read("mix.wav")
    with store.accounts.db() as db:
        db.execute("UPDATE account SET generation=1 WHERE id=?", (user,))
    assert a.get(
        url, params={**params, "key": latest["id"], "part": "mix"}
    ).status_code in (403, 409)


def test_bad_input(tmp_path):
    with pytest.raises(HTTPException):
        audio_desk.parse("00:00:01,000 --> 00:00:00,000\noops")
    source = tmp_path / "fake.wav"
    source.write_bytes(b"not a recording")
    with pytest.raises(HTTPException):
        audio_desk.verify_import(source)
