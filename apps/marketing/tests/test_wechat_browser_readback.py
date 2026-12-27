"""Synthetic account, durable receipt and GET-only MP session."""
from hashlib import sha256
import importlib
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from easel import wechat_browser_readback as readback
from easel.publish_operations import PublishOperations
from web import wechat_readback


SUBJECT = "gh_example"
FP = sha256(("wechat-oa:" + SUBJECT).encode()).hexdigest()
TITLE_HASH = sha256("标题".encode()).hexdigest()


@pytest.fixture
def desk(tmp_path, monkeypatch):
    store = PublishOperations(tmp_path / "publish")
    record, _ = store.create("wechat-oa", {
        "accountId": "alice", "bindingGeneration": 1, "wechatAccountFingerprint": FP,
        "title": "标题", "draft": True,
    })
    operation = record["operation_id"]
    with store.execution(operation):
        store.remote_succeeded(operation, {"media_id": "123456789", "success": True, "draft": True,
                                           "accountFingerprint": FP})
    actor = SimpleNamespace(account="alice", generation=2, fingerprint=FP, calls=0)
    base = tmp_path / "home" / ".easel-browser-profiles"
    (base / "WeixinMpProfile/Default").mkdir(parents=True)
    (tmp_path / "login").mkdir()
    (tmp_path / "login/wechat-oa-mp.json").write_text("{}")

    def require(account, request):
        if account != actor.account:
            raise HTTPException(403)

    def binding(platform, account, generation, action):
        assert action == "browser_draft_read"
        if generation != actor.generation:
            raise HTTPException(409)
        return SimpleNamespace(directory=tmp_path.resolve(), subject=SUBJECT, platform=platform,
                               account_id=account, generation=generation, mode="authentication")

    web = SimpleNamespace(_publish_store=lambda: store, _require_restored_outputs=lambda: None,
                          _require_publication_actor=require, _mp_login_status=lambda: {
                              "state": "success", "accountFingerprint": actor.fingerprint},
                          SHARED_SCRIPTS=tmp_path,
                          OPERATING_ACCOUNTS=SimpleNamespace(require_live_binding=binding))

    def fake(script, originals, profile_base, env):
        original, = originals
        assert profile_base == base and env["HOME"] == str(base.parent)
        assert original.media_id == "123456789" and original.title_hash == TITLE_HASH
        actor.calls += 1
        return {original.media_id: {"status": "present", "draftPages": [1]}}

    monkeypatch.setattr(readback, "probe", fake)
    app = FastAPI()
    app.include_router(wechat_readback.router(web))
    url = wechat_readback.PATH.format(operationId=operation) + "?accountId=alice&bindingGeneration=2"
    return TestClient(app), url, actor, store._directory(operation)


def test_readback_is_explicit_scoped_and_does_not_repair_or_dispatch(desk):
    client, url, actor, path = desk
    before = {p.name: p.read_bytes() for p in path.iterdir()}
    assert client.get(url).json()["status"] == "unchecked"
    assert actor.calls == 0
    result = client.post(url)
    assert result.status_code == 200
    data = result.json()
    assert data["originalSuccess"] and data["originalGeneration"] == 1
    assert data["bindingGeneration"] == 2 and data["status"] == "present" and data["observedAt"]
    assert client.get(url).json() == data
    assert "no-store" in result.headers["cache-control"]
    assert actor.calls == 1
    assert all((path / name).read_bytes() == content for name, content in before.items())
    assert list(path.parent.iterdir()) == [path]
    assert "标题" not in (path / "wechat-readback.json").read_text()
    for secret in (FP, "123456789"):
        assert secret not in (path / "wechat-readback.json").read_text() + result.text
    actor.generation = 3
    assert client.post(url).status_code == 409
    assert client.get(url[:-1] + "3").json()["status"] == "unchecked"


@pytest.mark.parametrize("change", ["account", "generation", "fingerprint", "receipt", "payload"])
@pytest.mark.parametrize("during", [False, True])
def test_scope_and_receipt_rechecked_before_persist(desk, monkeypatch, change, during):
    client, url, actor, path = desk

    def modify(*args):
        actor.calls += 1
        if change == "receipt":
            p = path / "receipt.json"
            p.write_text(p.read_text().replace("123456789", "123456788"))
        elif change == "payload":
            p = path / "operation.json"
            p.write_text(p.read_text().replace("标题", "修改"))
        else:
            setattr(actor, change, {"account": "bob", "generation": 3, "fingerprint": "a" * 64}[change])
        return "published"

    if not during:
        modify()
    monkeypatch.setattr(readback, "probe", modify)
    assert client.post(url).status_code in (403, 409)
    assert actor.calls == 1
    assert not (path / "wechat-readback.json").exists()


@pytest.fixture
def script(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "skills/shared/scripts"))
    return importlib.import_module("weixin_mp_readback")


class Requests:
    def __init__(self, drafts, published=(), switch=False):
        self.drafts = drafts
        self.published = published
        self.checks = 0
        self.switch = switch

    def get(self, url, *, timeout, max_redirects):
        assert max_redirects == 0 and url.startswith("https://mp.weixin.qq.com/")
        assert "edit" not in url and "login" not in url
        if url.endswith(".com/"):
            return SimpleNamespace(status=302, headers={"location": "/cgi-bin/home?t=home/index&token=9"})
        if "cgi-bin/home?" in url:
            self.checks += 1
            user = "gh_other" if self.switch and self.checks > 1 else SUBJECT
            return SimpleNamespace(status=200, text=lambda: f'user_name: "{user}"')
        data = {"base_resp": {"ret": 0}}
        if "appmsg?" in url:
            data["app_msg_info"] = {"item": self.drafts, "file_cnt": len(self.drafts)}
        else:
            assert "appmsgpublish?" in url
            data["publish_page"] = json.dumps({"publish_list": [
                {"publish_info": json.dumps(item)} for item in self.published]})
        return SimpleNamespace(status=200, text=lambda: json.dumps(data))


def publication(draft=123, deleted=0):
    return {"publish_info": {"draft_msgid": draft, "publish_status": 200, "in_profile": 1, "create_time": 1700000020},
            "appmsgex": [{"appmsgid": 987, "aid": "987_1", "create_time": 1700000000,
                           "itemidx": 1, "title": "标题", "is_deleted": deleted,
                           "link": "https://mp.weixin.qq.com/s/abcdefghijklm1234?token=private#extra"}]}


@pytest.mark.parametrize(("drafts", "published", "expected"), [
    ([{"app_id": 999, "title": "标题"}], [], "not_found"),
    ([{"app_id": 999, "title": "标题"}], [publication()], "published"),
    ([], [publication(deleted=1)], "deleted"),
    ([], [{"appmsgex": [{"appmsgid": 123}]}], "unconfirmed"),
    ([], [{"sent_info": {}}, publication()], "published"),
    ([{"app_id": 123, "title": "改稿"}], [], "changed"),
    ([{"app_id": 123, "title": "标题"}], [], "present"),
    ([{"title": "标题"}], [], "unconfirmed"),
    ([{"app_id": 123}, {"app_id": 123}], [], "unconfirmed"),
])
def test_exact_match_only(script, drafts, published, expected):
    request = Requests(drafts, published)
    assert script.inspect_session(request, FP, {"123": TITLE_HASH})["123"]["status"] == expected
    assert request.checks == 2


def test_scope_drift_fails_closed(script):
    with pytest.raises(script.Unconfirmed, match="recheck"):
        script.inspect_session(Requests([{"app_id": 123}], switch=True), FP, {"123": TITLE_HASH})["123"]


@pytest.mark.parametrize(("raw", "reason"), [
    ("busy", "busy"), ("identity", "identity"), ("platform response should remain private", "runner")
])
def test_redacted_failure_round_trip(desk, monkeypatch, raw, reason):
    client, url, actor, path = desk
    monkeypatch.setattr(readback, "probe", lambda *_: raw)
    result = client.post(url).json()
    assert result["status"] == "unconfirmed" and result["reason"] == reason
    assert client.get(url).json() == result
    assert "platform response" not in (path / "wechat-readback.json").read_text() + json.dumps(result)


def test_missing_receipt_and_duplicate_parameters_never_open_browser(desk):
    client, url, actor, path = desk
    assert client.post(url + "&bindingGeneration=1").status_code == 422
    assert client.post(url + "&accountId=bob").status_code == 422
    (path / "receipt.json").unlink()
    assert client.post(url).status_code == 409
    assert actor.calls == 0


def test_fails_before_list_access_on_wrong_subject(script):
    request = Requests([])
    with pytest.raises(script.Unconfirmed, match="identity"):
        script.inspect_session(request, "a" * 64, {"123": TITLE_HASH})["123"]
    assert request.checks == 1


def test_no_login_or_redirect_follow_on_expired_session(script):
    calls = []

    def expired(url, **kwargs):
        calls.append(url)
        assert kwargs["max_redirects"] == 0
        return SimpleNamespace(status=302, headers={"location": "https://example.org/cgi-bin/home?token=1"})

    with pytest.raises(script.Unconfirmed, match="session"):
        script.inspect_session(SimpleNamespace(get=expired), FP, {"123": TITLE_HASH})["123"]
    assert calls == ["https://mp.weixin.qq.com/"]


def test_missing_profile_cannot_start_or_fall_back(script, monkeypatch, tmp_path):
    monkeypatch.setenv("SUPERMARKETING_WECHAT_AUTH_DIR", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    with pytest.raises(script.Unconfirmed, match="profile"):
        script.run({"profileBase": str(tmp_path / "home" / ".easel-browser-profiles"),
                    "targets": {"123": TITLE_HASH}, "fingerprint": FP})
    assert not (tmp_path / "home").exists()


def test_private_link_is_trimmed_and_not_returned(desk, script, monkeypatch):
    client, url, _, path = desk
    result = script.inspect_session(Requests([], [publication()]), FP, {"123": "0" * 64})["123"]
    monkeypatch.setattr(readback, "probe", lambda *_: {"123456789": result})
    data = client.post(url).json()
    assert data["status"] == "published" and data["workId"] == "987_1"
    assert data["publishedAt"] == "2023-11-14T22:13:40+00:00"
    assert data["titleMatched"] is False and data["publiclyAccessible"] is None
    assert data["draftPages"] == [1] and data["publicationPages"] == [1]
    assert client.get(url).json() == data
    assert "articleUrl" not in data and "mp.weixin.qq.com" not in json.dumps(data)
    saved = json.loads((path / "wechat-readback.json").read_text())
    assert saved["articleUrl"] == "https://mp.weixin.qq.com/s/abcdefghijklm1234"
    assert "private" not in json.dumps(saved)


@pytest.mark.parametrize("alter", ["multi", "failed", "conflict", "unknown_deleted", "unsafe_link"])
def test_single_publication_only(script, alter):
    item = publication()
    article = item["appmsgex"][0]
    if alter == "multi":
        item["appmsgex"].append(article)
    elif alter == "failed":
        item["publish_info"]["publish_status"] = 500
    elif alter == "conflict":
        article["aid"] = "666_1"
    elif alter == "unknown_deleted":
        del article["is_deleted"]
    else:
        article["link"] = "https://mp.weixin.qq.com@evil.test/s/abcdefghijklmnop"
    result = script.inspect_session(Requests([], [item]), FP, {"123": TITLE_HASH})["123"]
    assert "articleUrl" not in result
    if alter == "unknown_deleted":
        assert result["status"] == "published" and result["deleted"] is None
    elif alter != "unsafe_link":
        assert result["status"] == "unconfirmed"


@pytest.mark.parametrize("found_page", [2, 4, 6])
def test_bounded_pagination_stops_on_exact_id(script, found_page):
    calls = []

    class Pages(Requests):
        def get(self, url, **kwargs):
            if "appmsgpublish?" not in url:
                return super().get(url, **kwargs)
            begin = len(calls) * 10
            assert f"begin={begin}&count=10" in url
            calls.append(begin)
            records = [publication(1000 + begin + i) for i in range(10)]
            if len(calls) == found_page:
                records[3] = publication()
            page = {"publish_list": [{"publish_info": json.dumps(item)} for item in records],
                    "total_count": 60, "publish_count": 5}
            return SimpleNamespace(status=200, text=lambda: json.dumps(
                {"base_resp": {"ret": 0}, "publish_page": json.dumps(page)}))

    result = script.inspect_session(Pages([]), FP, {"123": TITLE_HASH})["123"]
    assert result["publicationPages"] == list(range(1, min(5, found_page) + 1))
    assert len(calls) == min(found_page, 5)
    assert result["status"] == ("published" if found_page <= 5 else "not_found")


def test_sent_copy_id_is_a_lead_not_proof(script):
    info = publication()
    del info["publish_info"]
    info["copy_appmsg_id"] = 123
    info["sent_info"] = {"time": 1700000000, "is_published": 1}
    result = script.inspect_session(Requests([], [info]), FP, {"123": TITLE_HASH})["123"]
    assert result["status"] == "unconfirmed" and result["reason"] == "sent_hint"
    assert result["titleMatched"] is True and "workId" not in result and "articleUrl" not in result


def test_distinct_draft_pages_and_offset_stop(script):
    calls = []

    class Pages(Requests):
        def get(self, url, **kwargs):
            if "appmsg?" not in url:
                return super().get(url, **kwargs)
            assert f"begin={len(calls) * 10}&count=10" in url
            calls.append(url)
            page = {"file_cnt": 11, "next_offset": 10,
                    "item": [{"app_id": n} for n in range(1, 11)] if len(calls) == 1 else [{"app_id": 123}]}
            return SimpleNamespace(status=200, text=lambda: json.dumps(
                {"base_resp": {"ret": 0}, "app_msg_info": page}))

    result = script.inspect_session(Pages([]), FP, {"123": TITLE_HASH})["123"]
    assert result["draftPages"] == [1, 2] and result["publicationPages"] == []
    assert result["status"] == "present"


def test_page_projection_releases_only_requested_ids(script):
    records = [publication(123), publication(456), publication(789)]
    records[1]["appmsgex"][0]["title"] = "private"
    page = {"publish_list": [{"publish_info": json.dumps(item)} for item in records], "total_count": 3}
    raw = {"base_resp": {"ret": 0}, "publish_page": json.dumps(page)}
    results, incomplete, offset, signature = script.project_page(
        raw, "publications", {"123": TITLE_HASH, "789": "0" * 64}, 0)
    assert set(results) == {"123", "789"} and "private" not in json.dumps(results)
    assert results["123"]["titleMatched"] is True and results["789"]["titleMatched"] is False
    assert not incomplete and offset is None and len(signature) == 32


def test_corrupt_cache_cannot_expose_private_data(desk):
    client, url, actor, path = desk
    client.post(url)
    cache = path / "wechat-readback.json"
    data = json.loads(cache.read_text())
    data.update(status="published", workId="secret value", publicationPages=[1],
                articleUrl="https://mp.weixin.qq.com/cgi-bin/home?token=private")
    cache.write_text(json.dumps(data))
    result = client.get(url)
    assert result.status_code == 409 and "private" not in result.text and "secret" not in result.text
    assert actor.calls == 1


def test_page_with_partial_failure_keeps_successfully_read_pages(script):
    class Pages(Requests):
        def get(self, url, **kwargs):
            if "appmsgpublish?" in url:
                raise RuntimeError("backend private data")
            return super().get(url, **kwargs)

    result = script.inspect_session(Pages([]), FP, {"123": TITLE_HASH})["123"]
    assert result == {"status": "unconfirmed", "reason": "publications",
                      "draftPages": [1], "publicationPages": []}


def another(store, media, owner="alice", generation=2):
    record, _ = store.create("wechat-oa", {
        "accountId": owner, "bindingGeneration": generation, "wechatAccountFingerprint": FP,
        "title": "标题", "draft": True,
    })
    key = record["operation_id"]
    with store.execution(key):
        store.remote_succeeded(key, {"media_id": media, "success": True, "draft": True,
                                     "accountFingerprint": FP})
    return key


def batch_url(single_url):
    return wechat_readback.BATCH + "?" + single_url.split("?")[1]


def test_bounded_account_page_and_no_dispatch_from_get(desk):
    client, single, actor, path = desk
    store = PublishOperations(path.parent.parent)
    url = batch_url(single)
    second = another(store, "123")
    wrong = another(store, "234", owner="bob")
    another(store, "345", generation=3)
    listing = client.get(url + "&limit=1").json()
    assert listing["accountId"] == "alice" and listing["bindingGeneration"] == 2
    assert [item["operationId"] for item in listing["items"]] == [second]
    assert listing["nextCursor"] == second
    rest = client.get(url + "&limit=1&cursor=" + second).json()
    assert [item["operationId"] for item in rest["items"]] == [path.name]
    assert rest["nextCursor"] is None
    assert client.get(url + "&cursor=" + wrong).status_code == 409
    for ids in ([], [path.name] * 2, [second, wrong], ["a" * 32], [f"{i:032x}" for i in range(51)]):
        assert client.post(url, json={"operationIds": ids}).status_code in (403, 404, 409, 422)
    assert actor.calls == 0


def test_one_browser_read_rechecks_each_target_for_partial_changes(desk, monkeypatch):
    client, single, actor, path = desk
    store = PublishOperations(path.parent.parent)
    second = another(store, "222")
    third = another(store, "333")
    calls = []

    def probe(script, originals, base, env):
        calls.append([item.media_id for item in originals])
        store._path(second, "receipt.json").unlink()
        return {item.media_id: {"status": "present", "draftPages": [1]} for item in originals}

    monkeypatch.setattr(readback, "probe", probe)
    result = client.post(batch_url(single), json={"operationIds": [path.name, second]}).json()
    assert calls == [["123456789", "222"]]
    assert result["failedOperationIds"] == [second]
    assert [item["operationId"] for item in result["items"]] == [path.name]
    assert client.get(single).json()["status"] == "present"
    for key in (second, third):
        assert not store._path(key, "wechat-readback.json").exists()


def test_latest_failure_keeps_previous_evidence_but_disables_feedback(desk, script, monkeypatch):
    client, url, actor, path = desk
    store = PublishOperations(path.parent.parent)
    result = script.inspect_session(Requests([], [publication(123456789)]), FP, {"123456789": TITLE_HASH})
    monkeypatch.setattr(readback, "probe", lambda *_: result)
    accepted = client.post(url).json()
    assert accepted["feedbackEligible"] and accepted["workId"] == "987_1"
    source = readback.feedback_source(store, path.name, "alice", 2, FP)
    assert source["workId"] == "987_1" and source["originalGeneration"] == 1
    for scope in (("alice", 1, FP), ("bob", 2, FP), ("alice", 2, "b" * 64)):
        with pytest.raises(ValueError):
            readback.feedback_source(store, path.name, *scope)
    monkeypatch.setattr(readback, "probe", lambda *_: "timeout")
    failure = client.post(url).json()
    assert failure["lastConfirmed"] == accepted["lastConfirmed"] and failure["reason"] == "timeout"
    assert failure["status"] == "unconfirmed" and not failure["feedbackEligible"]
    assert client.get(url).json() == failure
    with pytest.raises(ValueError):
        readback.feedback_source(store, path.name, "alice", 2, FP)
    actor.generation = 3
    assert client.get(url[:-1] + "3").json()["lastConfirmed"] is None


@pytest.mark.parametrize("alter", ["success", "deleted", "failed", "incomplete", "empty", "mismatch"])
def test_legacy_sent_is_not_publication(script, alter):
    info = publication()
    del info["publish_info"]
    info.update(copy_appmsg_id=123, sent_info={"time": 1700000020, "is_published": 0},
                sent_status={"progress": 100, "fail": 0, "succ": 2, "total": 2},
                sent_result={"msg_status": 2})
    info["appmsgex"][0]["is_deleted"] = alter == "deleted"
    if alter == "failed":
        info["sent_result"]["msg_status"] = 7
    if alter == "incomplete":
        info["sent_status"]["progress"] = 99
    if alter == "empty":
        info["sent_status"].update(succ=0, total=0)
    if alter == "mismatch":
        info["sent_status"]["succ"] = 1
    result = script.inspect_session(Requests([], [info]), FP, {"123": TITLE_HASH})["123"]
    public = readback._observation(result)
    assert public["status"] == ("sent" if alter == "success" else "unconfirmed")
    assert public["publishedAt"] is None and "articleUrl" not in public
    if alter == "success":
        assert public["sentAt"] == "2023-11-14T22:13:40+00:00"


def test_batch_uses_one_session_and_one_read_per_page(script):
    request = Requests([{"app_id": 123, "title": "标题"}], [publication(456)])
    result = script.inspect_session(request, FP, {"123": TITLE_HASH, "456": TITLE_HASH, "789": TITLE_HASH})
    assert request.checks == 2
    assert [result[key]["status"] for key in ("123", "456", "789")] == ["present", "published", "not_found"]
    assert result["123"]["publicationPages"] == [] and result["456"]["publicationPages"] == [1]


@pytest.mark.parametrize("rights,allowed", [
    (["browser_draft"], True), (["browser_draft_read"], True),
    (["login"], False), (["collect"], False), ([], False),
])
def test_named_read_grant_does_not_grant_write_or_fall_back_to_another_session(
    tmp_path, monkeypatch, rights, allowed,
):
    from easel import account_auth
    from easel.operating_accounts import AccountDirectory

    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    directory = AccountDirectory(tmp_path)
    key = directory.command("create", {"action": "create", "displayName": "测试", "platform": "wechat-oa"},
                            {"wechat-oa"})["accountId"]
    directory.provision_wechat_binding("grant", key, SUBJECT)
    path = tmp_path / "authorized-bindings.json"
    grants = json.loads(path.read_text())
    grant = next(iter(grants.values()))
    grant["actions"] = ["identity", *rights]
    path.write_text(json.dumps(grants))
    context = directory.resolve(key, 1, "identity")
    profile = context.directory / "home/.easel-browser-profiles/WeixinMpProfile/Default"
    profile.mkdir(parents=True)
    marker = context.directory / "login/wechat-oa-mp.json"
    marker.parent.mkdir()
    marker.write_text("{}")
    calls = []

    def status():
        calls.append(account_auth.cache_key("wechat-oa-mp"))
        return {"state": "success", "accountFingerprint": FP}

    web = SimpleNamespace(OPERATING_ACCOUNTS=directory, _mp_login_status=status)
    if not allowed:
        with pytest.raises(HTTPException):
            wechat_readback.named_read_fingerprint(web, key, 1)
        assert calls == []
        return
    assert wechat_readback.named_read_fingerprint(web, key, 1) == FP
    assert calls == [(key, 1, "wechat-oa-mp")] and not account_auth.scoped()
    if rights == ["browser_draft_read"]:
        with pytest.raises(HTTPException):
            directory.resolve(key, 1, "browser_draft")
    with pytest.raises(HTTPException):
        directory.resolve(key, 1, "publish")
    with directory.db() as db:
        db.execute("CREATE TABLE source_choice (account TEXT, role TEXT)")
        db.execute("INSERT INTO source_choice VALUES (?, 'collect')", (key,))
    assert wechat_readback.named_read_fingerprint(web, key, 1) == FP
    with pytest.raises(HTTPException):
        directory.resolve(key, 1, "browser_draft")
    context.identity_hold.write_text("{}")
    with pytest.raises(HTTPException):
        wechat_readback.named_read_fingerprint(web, key, 1)
    context.identity_hold.unlink()
    marker.symlink_to(marker.rename(tmp_path / "global-marker"))
    with pytest.raises(HTTPException):
        wechat_readback.named_read_fingerprint(web, key, 1)
    assert len(calls) == 2


def test_problem_in_one_result_does_not_hide_other_matches(script):
    bad = publication(123)
    bad["appmsgex"][0]["link"] = "https://[broken"
    request = Requests([], [bad, publication(456)])
    result = script.inspect_session(request, FP, {"123": TITLE_HASH, "456": TITLE_HASH})
    assert result["123"]["status"] == "unconfirmed"
    assert result["456"]["status"] == "published"
