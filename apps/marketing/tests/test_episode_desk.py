from uuid import uuid4
import shutil
import subprocess

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from easel import (
    episode_desk,
    media_tasks,
    media_production,
    operating_accounts_api,
    manuscript_video,
)


@pytest.mark.skipif(
    not shutil.which("ffmpeg")
    or not shutil.which("ffprobe")
    or not manuscript_video._FONT,
    reason="local video tools and Chinese font",
)
def test_continuity(tmp_path, monkeypatch):
    root = tmp_path / "outputs"
    raw = root / "demo" / "input.mp4"
    raw.parent.mkdir(parents=True)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=25:duration=3",
            "-c:v",
            "libx264",
            raw,
        ],
        check=True,
    )
    store = media_tasks.MediaTasks(tmp_path, root, tmp_path / "operations")
    app = FastAPI()
    app.include_router(operating_accounts_api.routes(store.accounts, lambda: {}))
    app.include_router(media_tasks.routes(store, dict))
    client = TestClient(app)
    uid = store.accounts.command(
        str(uuid4()),
        {"action": "create", "platform": "x", "displayName": "demo"},
        {"x"},
    )["accountId"]
    assert client.post(f"/api/operating-accounts/{uid}/select").is_success
    base = "/api/media-tasks/production"
    path = "demo/input.mp4"
    version = client.get(base, params={"path": path}).json()["revision"]
    shot = dict(
        start=0.4,
        end=1.4,
        path=path,
        revision=version,
        caption="圆形",
        action="移动",
        position="bottom",
        sound="silent",
    )
    args = dict(
        workspaceScope=uid + "_0",
        commandId=str(uuid4()),
        series="示范",
        number=1,
        cast="圆形",
        shots=[shot, dict(shot, start=1.4, end=2.4)],
    )
    url = base + "/episodes"

    def post(job, status=200):
        result = client.post(url, json=job)
        assert result.status_code == status, result.text
        return result.json()

    with monkeypatch.context() as patch:

        def stop(*a):
            raise OSError

        patch.setattr(episode_desk, "assemble", stop)
        post(args, 503)
    assert client.get(url).json()[0]["state"] == "interrupted"
    original = post(args)
    assert all(t["reused"] == original["id"] for t in original["timeline"])
    assert original == post(args)
    assert original["spec"]["frames"] == 50 and original["state"] == "ready"
    assert TestClient(app).get(url).status_code == 403
    other = dict(
        args,
        parent=original["id"],
        commandId=str(uuid4()),
        shots=[shot, dict(shot, caption="改变")],
    )
    revised = post(other)
    assert revised["version"] == 2
    assert [item["reused"] for item in revised["timeline"]] == [original["id"], None]
    post(dict(other, commandId=str(uuid4())), 409)
    post(dict(other, number=2, commandId=str(uuid4()), cast="换角"), 409)
    post(dict(other, number=2, commandId=str(uuid4()), shots=[dict(shot, end=8)]), 422)
    next_ep = post(dict(other, number=2, commandId=str(uuid4())))
    assert next_ep["job"]["cast"] == args["cast"]
    with pytest.raises(HTTPException, match="引用"):
        media_production.protect(root, "demo")
    with store.accounts.db() as db:
        db.execute("UPDATE account SET generation=1 WHERE id=?", (uid,))
    assert client.get(url).json() == [] or client.get(url).status_code in (403, 409)
    post(args, 409)
