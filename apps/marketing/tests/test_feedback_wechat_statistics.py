"""Exercise real feedback and grant checks against a synthetic MP operation."""

from datetime import datetime
from hashlib import sha256
import json
from time import time
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from easel import feedback_observations, feedback_wechat_statistics as stats, wechat_browser_readback
from easel.operating_accounts import AccountDirectory
from easel.publish_operations import PublishOperations
from web import app as web, wechat_statistics


def test_uv_is_scoped_durable_and_never_a_view_count(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    directory = AccountDirectory(tmp_path)
    operations = PublishOperations(tmp_path / "requests")
    subject = "gh_synthetic"
    fp = sha256(("wechat-oa:"+subject).encode()).hexdigest()
    grant = tmp_path / "authorized-bindings.json"

    def authorize(*actions):
        grant.write_text(json.dumps({"mp": dict(mode="authentication", platform="wechat-oa", subject=subject,
                                                expires=time()+3600, actions=["identity", *actions])}))

    authorize("browser_draft_read", "collect")
    account = directory.command(str(uuid4()), dict(action="create", platform="wechat-oa", displayName="离线"),
                                web.LOGIN_RUNNERS)["accountId"]
    directory.command(str(uuid4()), dict(action="bind", accountId=account, generation=0, revision=1,
                                        grantId="mp"), web.LOGIN_RUNNERS)
    root = directory.resolve(account, 1, "collect").directory
    (root / "home/.easel-browser-profiles/WeixinMpProfile/Default").mkdir(parents=True)
    (root / "login").mkdir(exist_ok=True)
    (root / "login/wechat-oa-mp.json").write_text("{}")
    monkeypatch.setattr(web, "_require_restored_outputs", lambda: None)
    monkeypatch.setattr(web, "_publish_store", lambda: operations)
    monkeypatch.setattr(web, "OPERATING_ACCOUNTS", directory)
    monkeypatch.setattr(web, "_mp_login_status", lambda: dict(state="success", accountFingerprint=fp))
    monkeypatch.setattr(feedback_observations, "selected_account", lambda *_: account)
    monkeypatch.setattr(web, "_require_publication_actor", lambda owner, _: (
        None if owner == account else pytest.fail("wrong actor")))
    operation = operations.create("wechat-oa", dict(accountId=account, bindingGeneration=1,
        wechatAccountFingerprint=fp, title="本篇", body="未核实正文", draft=True))[0]["operation_id"]
    with operations.execution(operation):
        operations.remote_succeeded(operation, dict(media_id="1234", success=True, draft=True, accountFingerprint=fp))
    source = wechat_browser_readback.target(operations, operation)

    def confirm(status):
        wechat_browser_readback.refresh(operations, [source], 1, lambda: None, lambda _: {
            "1234": dict(status=status, titleMatched=True, deleted=status=="deleted", publicationPages=[1],
                         workId="321_1", articleUrl="https://mp.weixin.qq.com/s/123456789abcdef",
                         publishedAt="2025-01-01T00:00:00Z")})

    confirm("published")

    def restart():
        app = FastAPI()
        app.include_router(feedback_observations.routes(directory, web._verified_feedback_operation))
        app.include_router(wechat_statistics.router(web))
        return TestClient(app)

    client = restart()
    scope = dict(accountId=account, bindingGeneration=1)
    pub = client.post("/api/feedback/publications/from-operation", json=dict(scope, operationId=operation)).raise_for_status().json()
    path = wechat_statistics.PATH.format(publicationId=pub["publicationId"])
    calls = []
    raw = {}
    def read(script, context, fingerprint, publication, start, end):
        assert context.directory == root and fingerprint == fp and publication["publicationId"] == pub["publicationId"]
        calls.append((start, end))
        stamp = lambda day: int(datetime.fromisoformat(day+"T02:01:00+08:00").timestamp())
        result = dict(status="observed", workId="321_1", titleMatched=True, total_read_uv=0, ref_date="2025/01/01",
                      start=start, end=end, begin_timestamp=stamp(start), end_timestamp=stamp(end), timezone="Asia/Shanghai",
                      trendDate=None, lastDayCovered=None, reportingComplete=None, source="get_article_list", pages=3)
        result.update(raw)
        return result

    monkeypatch.setattr(stats, "runner", read)
    def post(**extra):
        return client.post(path, json={**scope, "requestId": str(uuid4()), **extra})

    def history():
        return client.get(path, params=scope).raise_for_status().json()

    assert history()["items"] == [] and not calls
    assert post(days=32).status_code == 422
    assert post(bindingGeneration=2).status_code == 409
    assert post(workId="other").status_code == 422
    lock = stats.FileLock(tmp_path / ("wechat-statistics-"+account+".lock"))
    with lock:
        assert post().status_code == 409
    assert not calls
    first = post().raise_for_status().json()
    assert first["reading"]["total_read_uv"] == 0 and first["revision"] == 1
    assert calls == [stats.dates(7)]
    client = restart()
    assert history()["items"] == [first]
    assert post(requestId=first["requestId"]).json() == first
    assert post(requestId=first["requestId"], days=1).status_code == 409
    assert post().json()["state"] == "reused"
    assert len(calls) == 1
    raw.update(pages=4)
    repeated = post(refresh=True).json()
    assert repeated["observationId"] == first["observationId"] and repeated["reading"]["pages"] == 4
    raw["total_read_uv"] = 23
    assert post(refresh=True).json()["revision"] == 2
    raw["total_read_uv"] = None
    assert post(refresh=True).json()["state"] == "failed"
    raw.update(total_read_uv=1, workId="999_1")
    assert post(days=1).json()["reading"] is None
    assert not client.get("/api/feedback").json()["observations"]
    assert not client.get("/api/feedback").json()["reports"]
    count = len(calls)
    with monkeypatch.context() as changes:
        changes.setattr(stats, "policy", lambda *_: {"feedbackMode": "人工导入"})
        assert "人工导入" in history()["blockedReason"] and post().status_code == 409
        changes.setattr(stats, "policy", lambda *_: {"feedbackMode": "主动读取", "reconcile": "每日最多 2 次"})
        assert post(refresh=True).status_code == 429
        changes.setattr(stats, "policy", lambda *_: {"feedbackMode": "主动读取", "reconcile": "每 2 小时读取"})
        assert post(refresh=True).status_code == 429
    lost = str(uuid4())
    with directory.db() as db:
        db.execute("INSERT INTO wechat_uv_request SELECT ?,account,generation,publication,days,start,end,requested,"
                   "'running',NULL,NULL,NULL,NULL FROM wechat_uv_request WHERE id=?", (lost, first["requestId"]))
    assert restart().get(path, params=dict(scope, requestId=lost)).json()["items"][0]["state"] == "unknown"
    assert post(requestId=lost).json()["state"] == "unknown" and len(calls) == count
    authorize("browser_draft_read")
    assert not history()["items"] and "collect" in history()["blockedReason"]
    assert post(requestId=first["requestId"]).status_code == 403
    authorize("collect")
    assert post().status_code == 403
    authorize("browser_draft_read", "collect")
    confirm("deleted")
    assert not history()["items"]
    assert post().status_code == 409 and len(calls) == count
