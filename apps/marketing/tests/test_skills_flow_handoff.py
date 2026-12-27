"""The canvas never obtains the delegated secret or creates a second draft."""

from uuid import uuid4
import json

from fastapi.testclient import TestClient
import pytest
from easel.operating_accounts import AccountDirectory
from web import app as web
IDEAS = "/api/ideas"
MANUSCRIPTS = "/api/manuscripts"
BODY = "第一段。\n\n中段。\n\n末段。"
SOURCE = "https://example.org/story"
ACCOUNT = "/api/operating-accounts"


def local():
    return TestClient(web.app, base_url="http://localhost:7860", headers={"Origin": "http://localhost:7860"})


@pytest.fixture
def http(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path / "operations"))
    monkeypatch.setenv("SUPERMARKETING_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setattr(web.OPERATING_ACCOUNTS, "root", AccountDirectory(tmp_path).root)
    out = tmp_path / "outputs"
    out.mkdir()
    monkeypatch.setattr(web, "OUTPUTS_DIR", out)
    monkeypatch.setattr(web, "IDEAS_FILE", out / "_ideas.json")
    monkeypatch.setattr(web, "SCHEDULE_FILE", out / "_schedule.json")
    monkeypatch.setattr(web, "_submit_publication", lambda *a, **kw: pytest.fail("must never publish"))
    return local()


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def draft(http, account="", platform="douyin", note=BODY):
    idea = ok(http.post(IDEAS, json=dict(title="稿件", note=note, source="线索", campaignId="cam",
                                        workId="w", accountId=account)))
    url = f"{IDEAS}/{idea['id']}/manuscripts"
    args = dict(platform=platform, accountId=account, bindingGeneration=0 if account else None,
                requestId=uuid4().hex, ideaRevision=1)
    receipt = ok(http.post(url, json=args))
    base = f"{MANUSCRIPTS}/{receipt['manuscriptId']}/variants/{receipt['variantId']}"
    return url, args, receipt, base


def enable(http, path, revision=1):
    return ok(http.put(path + "/edits/grant", json=dict(requestId="enable", baseRevision=revision, enabled=True)))["grantId"]


def manual_change(http, path, req, revision, action="edit", **data):
    return http.post(path + "/edits", json=dict(action=action, requestId=req, baseRevision=revision, **data))


def version(http, path):
    return ok(http.get(path.split("/variants/")[0]))["variants"][0]


def new_account(name, platform="douyin"):
    return web.OPERATING_ACCOUNTS.command(
        uuid4().hex, dict(action="create", displayName=name, platform=platform), {platform},
    )["accountId"]



ROOT = "/api/skills-flow/handoff"


def opened(http):
    account = new_account("画布甲")
    ok(http.post(f"{ACCOUNT}/{account}/select"))
    _, _, receipt, path = draft(http, account)
    grant = enable(http, path)
    params = dict(accountId=account, generation=0)
    (row,) = ok(http.get(ROOT, params=params))
    assert row["manuscriptId"] == receipt["manuscriptId"]
    assert grant not in json.dumps(row)
    target = {k: row[k] for k in ("manuscriptId", "variantId", "selection")}
    return path, params, target


def test_shared_draft_preview_replay_and_revocation(http):
    path, params, target = opened(http)

    def call(action="read", **extra):
        return http.post(ROOT + "/" + action, params=params, json=dict(target, **extra))

    current = ok(call())
    assert current["revision"] == 1 and not current["receipts"]
    change = dict(requestId=uuid4().hex, baseRevision=1, source=SOURCE)
    draft = ok(call("change", change=change))
    assert SOURCE in draft["body"] and ok(call()) == current
    proof = draft["preview"]
    assert (
        call(
            "change", change=dict(change, source=SOURCE + "2"), preview=proof
        ).status_code
        == 409
    )
    assert (
        call("change", change=dict(change, confirmed=True), preview=proof).status_code
        == 422
    )
    assert call(selection="f" * 64).status_code == 403
    assert (
        http.get(ROOT, params=params, headers={"X-Flow-Grant": "denied"}).status_code
        == 403
    )
    receipt = ok(call("change", change=change, preview=proof))["receipt"]
    assert receipt["revision"] == 2 and receipt["reviewInvalidated"]
    assert ok(call("change", change=change, preview=proof))["receipt"] == receipt
    assert ok(call())["receipts"] == [receipt]
    assert len(ok(http.get("/api/manuscripts"))["items"]) == 1
    change = dict(requestId=uuid4().hex, baseRevision=2, title="修改标题")
    proof = ok(call("change", change=change))["preview"]
    ok(
        http.put(
            path + "/edits/grant",
            json=dict(requestId="off", baseRevision=2, enabled=False),
        )
    )
    for enabled in (False, True):
        if enabled:
            ok(
                http.put(
                    path + "/edits/grant",
                    json=dict(requestId="new", baseRevision=2, enabled=True),
                )
            )
        assert call().status_code == 403
        assert call("change", change=change, preview=proof).status_code == 403
    assert version(http, path)["revision"] == 2


def test_shared_draft_conflict_and_switch(http):
    path, params, target = opened(http)
    change = dict(requestId=uuid4().hex, baseRevision=1, title="候选标题")
    url = ROOT + "/change"
    body = dict(target, change=change)
    proof = ok(http.post(url, params=params, json=body))["preview"]
    ok(manual_change(http, path, "manual", 1, title="工作室修改"))
    sent = dict(body, preview=proof)
    assert (
        ok(http.post(url, params=params, json=sent))["receipt"]["status"]
        == "conflict"
    )
    assert version(http, path)["title"] == "工作室修改"
    assert (
        http.post(url, params={**params, "generation": 1}, json=sent).status_code == 409
    )
    for account in (new_account("画布乙"), params["accountId"]):
        ok(http.post(f"{ACCOUNT}/{account}/select"))
        assert http.post(ROOT + "/read", params=params, json=target).status_code == 403
        assert http.post(url, params=params, json=sent).status_code == 403
