"""Link only original operations with current, scoped and positive offline MP evidence."""

from hashlib import sha256
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from easel import feedback_observations, wechat_browser_readback as readback
from easel.operating_accounts import AccountDirectory
from easel.publish_operations import PublishOperations
from web import app as web, wechat_readback


def test_feedback_from_current_wechat_receipt(tmp_path, monkeypatch):
    account = str(uuid4())
    directory = AccountDirectory(tmp_path)
    directory.root = tmp_path / "ops"
    operations = PublishOperations(tmp_path / "requests")
    fp = sha256(b"wechat-oa:gh_offline").hexdigest()
    login = [fp]
    active = [2]
    monkeypatch.setattr(web, "_require_restored_outputs", lambda: None)
    monkeypatch.setattr(web, "_publish_store", lambda: operations)
    monkeypatch.setattr(web, "OPERATING_ACCOUNTS", directory)
    monkeypatch.setattr(directory, "get", lambda _: dict(platform="wechat-oa", displayName="离线", bindingGeneration=active[0]))
    monkeypatch.setattr(feedback_observations, "selected_account", lambda *_: account)
    monkeypatch.setattr(readback, "probe", lambda *_: pytest.fail("local records only"))

    def named(_, owner, generation):
        assert owner == account and generation == active[0]
        if not login[0]:
            raise HTTPException(403)
        return login[0]

    monkeypatch.setattr(wechat_readback, "named_read_fingerprint", named)
    app = FastAPI()
    app.include_router(feedback_observations.routes(directory, web._verified_feedback_operation))
    client = TestClient(app)
    path = "/api/feedback/publications/from-operation"
    link = "https://mp.weixin.qq.com/s/abCDe0123456789"
    published = "2025-01-01T00:00:00+00:00"

    def draft(number):
        record, _ = operations.create("wechat-oa", {
            "accountId": account, "bindingGeneration": 1, "wechatAccountFingerprint": fp,
            "title": "原稿" + str(number), "body": "未从后台读到的原稿正文", "draft": True,
        })
        op = record["operation_id"]
        with operations.execution(op):
            operations.remote_succeeded(op, {"media_id": str(number), "success": True, "draft": True,
                                             "accountFingerprint": fp})
        return op

    def seen(op, generation=2, **patch):
        target = readback.target(operations, op)
        result = dict(status="published", titleMatched=True, deleted=False, articleUrl=link,
                      publishedAt=published, publicationPages=[1], workId="999_1")
        readback.refresh(operations, [target], generation, lambda: None,
                         lambda _: {target.media_id: {**result, **patch}})

    def associate(op, **patch):
        return client.post(path, json={**dict(accountId=account, operationId=op, bindingGeneration=2), **patch})

    op = draft(123)
    assert associate(op).status_code == 409
    seen(op, 1)
    assert associate(op).status_code == 409
    for patch in [dict(status="sent", sentAt=published), dict(status="deleted", deleted=True),
                  dict(status="present"), dict(status="unconfirmed"), dict(titleMatched=False),
                  dict(workId="123_2"), dict(publishedAt=None), dict(articleUrl=None),
                  dict(articleUrl=link+"?token=private")]:
        seen(op, **patch)
        assert associate(op).status_code == 409
    seen(op)
    assert associate(op, accountId=str(uuid4())).status_code == 403
    assert associate(op, bindingGeneration=1).status_code == 409
    login[0] = "a"*64
    assert associate(op).status_code == 409
    login[0] = None
    assert associate(op).status_code == 403
    login[0] = fp
    result = associate(op).raise_for_status()
    body = result.json()
    assert body["originalGeneration"] == 1 and body["bindingGeneration"] == 2
    assert body["publishedAt"] == published and body["workLink"] == link and body["platformWorkId"] == "999_1"
    assert body["actualText"] is None and body["sameAsDelivered"] is None and body["publiclyAccessible"] is None
    assert fp not in result.text and "未从后台" not in result.text
    seen(op)
    assert associate(op).json() == body
    inbox = client.get("/api/feedback/inbox", params=dict(accountId=account, generation=2)).json()
    assert len(inbox["items"]) == 1 and inbox["items"][0]["status"] == "done"
    assert inbox["reconciliation"]["items"][0]["windowStart"] == published
    seen(op, status="unconfirmed")
    assert associate(op).status_code == 409
    for number, patch in [(124, dict(workId="998_1")), (125, dict(articleUrl=link+"foo"))]:
        other = draft(number)
        seen(other, **patch)
        assert associate(other).status_code == 409
    assert len(client.get("/api/feedback").json()["publications"]) == 1

    active[0] = 3
    assert associate(op, bindingGeneration=3).status_code == 409
    seen(op, generation=3)
    assert associate(op, bindingGeneration=3).json() == body
    assert len(client.get("/api/feedback").json()["publications"]) == 1
    seen(op, generation=3, workId="888_1")
    assert associate(op, bindingGeneration=3).status_code == 409
