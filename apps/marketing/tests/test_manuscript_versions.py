"""Offline editorial milestones, snapshot selection and access boundaries."""
from time import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from web import app as web


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def draft(tmp_path, monkeypatch):
    monkeypatch.setattr(web.OPERATING_ACCOUNTS, "root", tmp_path / "operations")
    monkeypatch.setattr(web, "OUTPUTS_DIR", tmp_path)
    monkeypatch.setattr(web, "SCHEDULE_FILE", tmp_path / "_schedule.json")
    monkeypatch.setattr(web, "_submit_publication", lambda *a, **kw: pytest.fail("unexpected dispatch"))
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path / "operations"))
    client = TestClient(web.app, base_url="http://localhost:7860", headers={"Origin": "http://localhost:7860"})
    try:
        def select(name):
            account = web.OPERATING_ACCOUNTS.command(uuid4().hex,
                dict(action="create", platform="douyin", displayName=name), {"douyin"})["accountId"]
            ok(client.post("/api/operating-accounts/" + account + "/select"))
            return account
        owner = select("甲")
        Image.new("RGB", (20, 10), "blue").save(tmp_path / "map.png")
        source = ok(client.post("/api/manuscripts", json=dict(title="旅行", body="来源稿")))
        path = "/api/manuscripts/" + source["id"] + "/variants"
        version = ok(client.put(path, json=dict(platform="douyin", format="image", accountId=owner,
                                                 title="出发", body="初稿", media=["map.png"])))
        yield client, owner, select, path + "/" + version["changedVariantId"]
    finally:
        client.close()


def test_milestones_are_immutable(draft):
    client, _, _, path = draft
    versions = path + "/edits/versions?revision="
    ok(client.post(path + "/review", json=dict(revision=1, confirmed=True)))
    ok(client.post(path + "/edits", json=dict(action="edit", requestId="replace", baseRevision=2, body="终稿")))
    ok(client.post(path + "/review", json=dict(revision=3, confirmed=True)))
    ok(client.post(path + "/record", json=dict(revision=4, confirmed=True, date="2026-10-18",
                                              url="https://www.douyin.com/video/12345")))
    before = {p: p.read_bytes() for p in web.OUTPUTS_DIR.rglob("*.json")}
    rows = ok(client.get(versions + "5"))
    assert [r["kind"] for r in rows] == ["manual", "confirmed", "confirmed", "initial", "original"]
    assert [r["body"] for r in rows] == ["终稿", "终稿", "初稿", "初稿", "来源稿"]
    assert rows[0]["day"] == "2026-10-18"
    assert ok(client.get(versions + "5")) == rows
    assert all(p.read_bytes() == data for p, data in before.items())
    assert client.get(versions + "4").status_code == 409
    assert "versionFacts" not in ok(client.get(path + "/edits"))


def test_inaccessible_bytes_and_subject(draft, monkeypatch):
    client, owner, select, path = draft
    versions = path + "/edits/versions"
    url = versions + "?revision=1"
    image = versions + "/1/images/0?revision=1"
    result = client.get(url)
    assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
    assert owner not in result.text and "map.png" not in result.text and "mediaHashes" not in result.text
    assert client.get(image).status_code == 200
    (web.OUTPUTS_DIR / "map.png").write_bytes(b"changed")
    assert client.get(image).status_code == 404
    select("乙")
    assert client.get(url).status_code == client.get(image).status_code == 403
    ok(client.post("/api/operating-accounts/" + owner + "/select"))
    monkeypatch.setattr(web.OPERATING_ACCOUNTS, "_grants", lambda: {"mock": dict(
        platform="douyin", mode="simulation", subject="offline", actions=["identity"], expires=time() + 180)})
    web.OPERATING_ACCOUNTS.command(uuid4().hex,
        dict(action="bind", accountId=owner, grantId="mock", revision=1, generation=0), {"douyin"})
    assert client.get(url).status_code == client.get(image).status_code == 409
