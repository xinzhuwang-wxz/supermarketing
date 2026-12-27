from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from easel import community, operating_accounts_api, marketing_signals
from easel.feedback_observations import Feedback
from easel.operating_accounts import AccountDirectory


def test_import_review_and_research(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    directory = AccountDirectory(tmp_path)
    account = directory.command(
        str(uuid4()),
        {"action": "create", "platform": "douyin", "displayName": "演练"},
        {"douyin"},
    )["accountId"]
    pub = Feedback(directory).publish_operation(
        account,
        {
            "operationId": "a" * 32,
            "accountId": account,
            "platform": "douyin",
            "observedAt": "2026-01-01T00:00:00Z",
            "workLink": "https://www.douyin.com/video/123456",
            "deliveredTitle": "原提交",
            "actualTitle": "试验",
        },
    )
    app = FastAPI()
    app.include_router(operating_accounts_api.routes(directory, dict))
    app.include_router(community.routes(directory))
    app.include_router(
        marketing_signals.routes(
            directory.root,
            lambda: [],
            None,
            lambda r: operating_accounts_api.selected_account(directory, r),
            directory=directory,
        )
    )
    c = TestClient(app)
    c.post("/api/operating-accounts/" + account + "/select").raise_for_status()
    api = "/api/community/" + pub["publicationId"]
    scope = dict(accountId=account, bindingGeneration=0, actor="演练员")

    def upload(name, content):
        return c.post(
            api + "/import",
            json={
                **scope,
                "name": name,
                "content": content,
                "question": "报名",
                "coverage": "首日热评",
            },
        )

    data = "id,text,time,quote\n01,什么时候？,昨日,报名\n02,,,"
    assert upload("one.csv", data).raise_for_status().json()["missingText"] == 1
    assert upload("one.csv", data).json()["replayed"]
    assert (
        upload(
            "two.json", '[{"text":"什么时候？","time":"昨日","quote":"报名","id":"01"}]'
        ).json()["duplicates"]
        == 1
    )
    assert upload("three.txt", "报名\n报名").json()["added"] == 1
    assert upload("four.csv", "id,text\n03,先写\n01,冲突").status_code == 409
    view = api + "?accountId=" + account
    samples = c.get(view).json()["samples"]
    assert len(samples) == 2
    assert TestClient(app).get(view).status_code == 403

    def decide(action, revision, body=""):
        return c.post(
            api + "/" + samples[-1]["id"] + "/decide",
            json={
                **scope,
                "action": action,
                "reason": "核对",
                "body": body,
                "revision": revision,
            },
        )

    assert decide("draft", 1, "周五").is_success
    assert decide("review", 2, "周六").status_code == 409
    assert decide("review", 2, "周五").json()["status"] == "reviewed"
    assert decide("receipt", 3, "人工回填").json()["status"] == "reported"
    sid = decide("research", 4).raise_for_status().json()["signal"]
    assert decide("correct", 5, "何时开始？").is_success
    signal = c.get("/api/marketing-signals").json()["signals"][0]
    assert signal["id"] == sid and signal["revisions"][-1]["evidence"] == "何时开始？"
    assert decide("withdraw", 6).json()["status"] == "withdrawn"
