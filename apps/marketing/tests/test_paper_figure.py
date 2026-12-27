from hashlib import sha256
from io import BytesIO
from uuid import uuid4

import pymupdf
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from easel import media_tasks, operating_accounts_api, paper_figure


def test_figure_library_lifecycle(tmp_path, monkeypatch):
    root = tmp_path / "outputs"
    root.mkdir()
    store = media_tasks.MediaTasks(tmp_path, root, tmp_path / "operations")
    app = FastAPI()
    app.include_router(operating_accounts_api.routes(store.accounts, lambda: {}))
    app.include_router(media_tasks.routes(store, dict))
    editor, guest = TestClient(app), TestClient(app)
    user = store.accounts.command(str(uuid4()), {
        "action": "create", "platform": "x", "displayName": "test",
    }, {"x"})["accountId"]
    assert editor.post(f"/api/operating-accounts/{user}/select").is_success
    url = "/api/media-tasks/production"
    scope = user + "_0"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page(width=400, height=300).insert_text((100, 130), "Figure 1")
        original = doc.tobytes()

    def upload(client, raw, name="original.pdf"):
        return client.post(url + "/paper", files={"file": (name, raw)}, data={"workspaceScope": scope})

    assert upload(guest, original).status_code == 409
    assert upload(editor, original, "../original.pdf").status_code == 422
    assert upload(editor, b"unreadable").status_code == 422
    source = upload(editor, original).json()["files"][0]["path"]
    assert upload(editor, original).json()["files"][0]["path"] == source
    assert guest.get(url, params={"path": source}).status_code == 403

    def job(file, operation, **fields):
        revision = editor.get(url, params={"path": file}).json()["revision"]
        return dict(path=file, operation=operation, workspaceScope=scope, revision=revision,
                    commandId=str(uuid4()), **fields)

    assert editor.post(url, json=job(source, "page", page=3)).status_code == 422
    page = editor.post(url, json=job(source, "page", page=2)).json()["output"]["path"]
    data = dict(title="Study", version="v1", figure="Fig. 1", box=[10, 20, 65, 80],
                axes="group / seconds", sample="20 per layout", comparison="A vs B",
                finding="12 vs 9", limit="one reader")
    request = job(page, "figure_card", explanation=data)
    assert editor.post(url, json=job(source, "figure_card", explanation=data)).status_code == 422
    for change in (dict(box=[15, 20, 2, 99]), dict(limit=" "), dict(box=[0, 0, 150, 80])):
        assert editor.post(url, json=dict(request, explanation={**data, **change})).status_code == 422

    def capture(image, draft, reference):
        # Exercise the real crop and library path even on hosts without a CJK font.
        assert reference == "v1 · 第 2 页 · Fig. 1"
        assert draft.finding == data["finding"]
        buffer = BytesIO()
        image.save(buffer, "PNG")
        return buffer.getvalue()

    monkeypatch.setattr(paper_figure, "card", capture)
    row = editor.post(url, json=request).json()
    assert editor.post(url, json=request).json() == row
    assert row["parameters"]["原件摘要"] == sha256(original).hexdigest()
    assert row["explanation"]["box"] == data["box"]
    target = row["output"]["path"]
    assert Image.open(root / target).size == (446, 366)
    assert guest.get(url, params={"path": target}).status_code == 403
    assert editor.post(url, json={**request, "operation": "figure_video"}).status_code == 409
    (root / source).write_bytes(b"changed")
    assert editor.post(url, json=dict(request, commandId=str(uuid4()))).status_code in (403, 409)
