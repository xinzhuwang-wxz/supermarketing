"""Account-scoped community research through the real offline router and signal store."""

import json
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from easel import community, marketing_signals, operating_accounts_api
from easel.feedback_observations import Feedback, encoded
from easel.operating_accounts import AccountDirectory


def test_cross_work_research_and_correction(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    directory = AccountDirectory(tmp_path)
    store = Feedback(directory)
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

    def account(name):
        return directory.command(
            str(uuid4()), dict(action="create", platform="douyin", displayName=name), {"douyin"}
        )["accountId"]

    a, b = account("甲"), account("乙")

    def select(key):
        c.post("/api/operating-accounts/" + key + "/select").raise_for_status()

    def setup(key, number, kind="import"):
        select(key)
        pub = store.publish_operation(
            key,
            dict(
                accountId=key,
                operationId=uuid4().hex,
                platform="douyin",
                observedAt="2026-01-01T00:00:00Z",
                workLink=f"https://www.douyin.com/video/12345{number}",
                deliveredTitle="原提交",
                actualTitle=str(number),
                bindingGeneration=0,
            ),
        )
        pid = pub["publicationId"]
        if kind != "import":
            with store.db() as db:
                db.execute(
                    "UPDATE feedback_operation_publication SET body=? WHERE id=?",
                    (encoded(dict(pub, source=kind)), pid),
                )
        path = "/api/community/" + pid
        upload(path, key, str(number))
        return path

    def upload(path, key, text, question="怎么报名", time="2026-01-02T09:00:00+08:00"):
        rows = [dict(text=text, topic="报名", time=time, quote="公告", parentId="123"), {}]
        return (
            c.post(
                path + "/import",
                json=dict(
                    accountId=key,
                    bindingGeneration=0,
                    actor="编辑",
                    name="sample.json",
                    content=json.dumps(rows),
                    question=question,
                    coverage="只看首日",
                ),
            )
            .raise_for_status()
            .json()
        )

    other = setup(b, 1)
    sim = setup(a, 2, "simulation")
    setup(a, 3, "manual")
    one, two = setup(a, 4), setup(a, 5)
    upload(one, a, "时间未知", time="昨天")
    upload(two, a, "另一个问题", "报名是否收费")
    scope = dict(accountId=a, bindingGeneration=0, actor="编辑", reason="核查入口")

    def view(path=one, **params):
        return c.get(path + "/topics", params=dict(accountId=a, **params)).raise_for_status().json()

    def signals():
        return c.get("/api/marketing-signals").raise_for_status().json()["signals"]

    assert c.get(other + "/topics", params=dict(accountId=a)).status_code == 404
    assert c.get(one + "/topics", params=dict(accountId=b)).status_code == 403
    assert view(sim)["groups"][0]["samples"][0]["text"] == "2"
    assert view()["missingDates"] == 1 and len(view()["groups"]) == 2
    dates = dict(start="2026-01-02", end="2026-01-02")

    def current():
        return next(
            g
            for g in view(**dates)["groups"]
            if g["filters"]["question"] == "怎么报名" and g["filters"]["topic"] == "报名"
        )

    group = current()
    assert group["counts"] == {"publications": 2, "works": 0, "unknownWorks": 2}
    with store.db() as db:
        for path in (one, two):
            pid = path.rsplit("/", 1)[1]
            pub = dict(store.publication(db, a, pid), workId="one-original")
            db.execute("UPDATE feedback_operation_publication SET body=? WHERE id=?", (encoded(pub), pid))
    group = current()
    assert group["counts"] == {"publications": 2, "works": 1, "unknownWorks": 0}
    assert len({s["link"] for s in group["samples"]}) == 2
    assert {s["text"] for s in group["samples"]} == {"4", "5"}
    assert all(s["quote"] == "公告" and s["missingText"] == 1 for s in group["samples"])
    assert not view(start="2026-01-03")["groups"]
    assert (
        c.get(
            one + "/topics", params=dict(accountId=a, start="2026-02-01", end="2025-01-01")
        ).status_code
        == 422
    )

    def research(path, g, **scope_override):
        return c.post(
            path + "/topics/research",
            json={**scope, **dates, "groupId": g["id"], "digest": g["digest"], **scope_override},
        )

    def change(path, revision, action, **fields):
        sid = next(s["id"] for s in group["samples"] if path.endswith(s["publicationId"]))
        return c.post(
            path + "/" + sid + "/decide", json=dict(**scope, revision=revision, action=action, **fields)
        ).raise_for_status()

    change(two, 1, "classify", topic="报名", counterexample=True)
    assert research(one, group).status_code == 409
    updated = current()
    assert research(sim, updated).status_code == 409
    assert research(one, updated, bindingGeneration=1).status_code == 409
    receipt = research(one, updated).raise_for_status().json()
    assert research(two, updated).json() == dict(receipt, replayed=True)
    assert signals()[0]["revisions"][-1]["counterexample"] == "5"
    assert "2 条发表记录 · 已确认 1 部独立原作" in signals()[0]["revisions"][-1]["evidence"]
    change(two, 2, "correct", body="无需报名")
    assert signals()[0]["revisions"][-1]["counterexample"] == "无需报名"
    change(one, 1, "classify", topic="其他")
    assert len(current()["samples"]) == 1
    upload(one, a, "新评论")
    assert current()["current"] is False
    assert research(two, current()).json()["signal"] == receipt["signal"]
    assert len(signals()) == 1
    change(two, 3, "withdraw")
    assert signals()[0]["revisions"][-1]["counterexample"] == ""
    last = current()["samples"][0]
    c.post(
        one + "/" + last["id"] + "/decide", json=dict(**scope, revision=1, action="withdraw")
    ).raise_for_status()
    assert view(**dates)["history"][0]["signal"] == receipt["signal"]
    assert signals()[0]["revisions"][-1]["withdrawn"]
    assert research(one, updated).status_code == 409
    previous = view()["savedRanges"][0]
    assert previous["signal"] == receipt["signal"] and previous["start"] == dates["start"]
    get = directory.get
    with monkeypatch.context() as patch:
        patch.setattr(directory, "get", lambda key: dict(get(key), bindingGeneration=1))
        assert c.get(one + "/topics", params=dict(accountId=a)).status_code == 409
        assert research(one, updated).status_code == 409
        assert signals() == []
    select(b)
    assert signals() == []
