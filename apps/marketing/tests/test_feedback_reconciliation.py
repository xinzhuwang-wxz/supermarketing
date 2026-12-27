"""Only local ledgers and the existing feedback router. No channel credentials."""

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from easel import feedback_observations
from easel.feedback_observations import Feedback
from easel.feedback_reconciliation import plan, project
from easel.operating_accounts import AccountDirectory


def test_work_queue_from_receipt_time_and_observations(tmp_path, monkeypatch):
    directory = AccountDirectory(tmp_path)
    directory.root = tmp_path / "offline"
    account = str(uuid4())
    monkeypatch.setattr(feedback_observations, "selected_account", lambda *_: account)
    monkeypatch.setattr(directory, "get", lambda _: {"bindingGeneration": 2, "displayName": "本机账号"})
    store = Feedback(directory)
    pub = store.publish_operation(account, dict(
        operationId="a"*32, accountId=account, bindingGeneration=2, platform="douyin",
        observedAt="2025-06-01T09:00:00Z", workLink="https://www.douyin.com/video/123456",
        deliveredTitle="原片", actualTitle="原片",
    ))

    def restart():
        app = FastAPI()
        app.include_router(feedback_observations.routes(directory))
        return TestClient(app)

    client = restart()
    query = dict(accountId=account, generation=2)

    def read():
        return client.get("/api/feedback/inbox", params=query).raise_for_status().json()["reconciliation"]

    def record(**kw):
        params = {"generation": 2}
        if kw.get("source") != "simulation":
            params["reconciliationTask"] = first["taskId"]
        return client.post("/api/feedback/observations", params=params, json={**event, **kw}).raise_for_status().json()

    assert read()["counts"] == {"clock": 1}
    for params, code in ((dict(accountId=account, generation=1), 409), (dict(accountId=str(uuid4()), generation=2), 403)):
        assert client.get("/api/feedback/inbox", params=params).status_code == code
    when = dict(accountId=account, bindingGeneration=2, publicationId=pub["publicationId"],
                publishedAt="2025-06-01T08:00:00+08:00", evidence="页面", baseRevision=0)
    client.post("/api/feedback/publications/time", json=when).raise_for_status()
    first, later = read()["items"]
    assert first["hours"] == 24 and later["hours"] == 168
    assert first["windowStart"] == "2025-06-01T00:00:00+00:00"
    event = dict(accountId=account, scope="work", publicationId=pub["publicationId"], source="manual",
                 eventId="absent", metric="views", revision=1, windowStart=first["windowStart"],
                 windowEnd=first["windowEnd"], observedAt=first["windowEnd"], evidence="未出数", value=None)
    record(source="simulation", eventId="test", value=500)
    assert read()["items"][0]["readings"][0]["issue"] == "尚未入账"
    record(missingReason="尚未统计")
    assert read()["items"][0]["readings"][0]["issue"] == "尚未统计"
    fix = dict(eventId="corrected", revision=2, supersedes="absent", reason="收到更正", value=0,
               sourceReceivedAt="2025-06-02T06:00:00Z")
    assert not record(**fix)["duplicate"]
    assert record(**fix)["duplicate"]
    client = restart()
    assert read()["counts"] == {"done": 1, "pending": 1}
    done = read()["items"][0]
    assert done["taskId"] == first["taskId"] and done["readings"][0]["late"]
    assert done["readings"][0]["revision"] == 2 and done["readings"][0]["value"] == 0
    assert len(store.overview(account)["reports"]) == 3
    client.post("/api/feedback/publications/time", json={
        **when, "baseRevision": 1, "publishedAt": "2025-06-01T07:00:00+08:00",
    }).raise_for_status()
    assert read()["counts"] == {"pending": 2}
    stale = client.post("/api/feedback/observations",
                        params={"generation": 2, "reconciliationTask": first["taskId"]},
                        json={**event, "revision": 3, "supersedes": "corrected", "reason": "变更",
                              "eventId": "stale", "value": 1})
    assert stale.status_code == 409 and "发表时间" in stale.json()["detail"]
    assert len(store.overview(account)["reports"]) == 3


def test_window_policy_early_incomplete_and_isolated_data():
    policy = dict(measurement="发表后 24 小时、72 小时，阅读量、互动率", version=4,
                  reconcile="每 6 小时核对，允许延迟 2 小时，回看 7 天，时区 Asia/Shanghai")
    assert plan(policy)["timezone"] == "Asia/Shanghai"
    assert plan(dict(measurement="24、72 小时"))["hours"] == [24, 72]
    assert plan(policy)["hours"] == [24, 72]
    pub = dict(accountId="a", bindingGeneration=1, publicationId="p", deliveryId="d",
               actualTitle="甲", operationId=None, versionId="v", windowPlan=plan(policy), publishedAt="2025-01-01T00:00:00Z")
    calendar = dict(
        publications=[pub, dict(pub, publicationId="earlier"), dict(pub, publicationId="other", bindingGeneration=2)],
        simulations=[dict(pub, publicationId="s", simulatedAt=pub["publishedAt"])],
        observations=[],
    )
    now = datetime(2025, 1, 2, 1, tzinfo=timezone.utc)

    def queue():
        return project(calendar, 1, policy, now=now)

    assert queue()["counts"] == queue()["simulationCounts"] == {"pending": 1, "scheduled": 1}
    base = dict(publicationId="earlier", scope="work", source="import", observationBasis="observed",
                windowStart=pub["publishedAt"], windowEnd="2025-01-02T00:00:00Z",
                observedAt="2025-01-02T00:00:00Z", sourceReceivedAt=None, recordedAt=now.isoformat(),
                metric="views", value=20, denominatorValue=None, revision=1, eventId="e")
    calendar["observations"] = [
        dict(base, observedAt="2025-01-01T23:00:00Z"),
        dict(base, metric="engagement_rate", denominatorValue=0),
        dict(base, scope="account", revision=3),
        dict(base, publicationId="other", revision=3),
    ]
    work = next(item for item in queue()["items"] if not item["simulation"])
    assert [r["issue"] for r in work["readings"]] == ["观察早于窗口截止", "曝光分母为零"]
    assert not work["overdue"]
    calendar["observations"].extend([dict(base, revision=2),
                                     dict(base, metric="engagement_rate", denominatorValue=100, revision=2)])
    assert queue()["counts"] == {"done": 1, "scheduled": 1}
    assert queue()["simulationCounts"] == {"pending": 1, "scheduled": 1}


def test_package_change_cannot_replace_first_confirmed_work_policy(tmp_path, monkeypatch):
    from easel.account_packages import AccountPackages, EMPTY
    from easel.feedback_observations import PublicationTime
    from easel.feedback_inbox import policy

    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    directory = AccountDirectory(tmp_path)
    account = directory.command(str(uuid4()), dict(action="create", platform="douyin", displayName="离线"),
                                {"douyin"})["accountId"]
    packages = AccountPackages(directory)
    store = Feedback(directory)

    def activate(version, measurement):
        revision = 2 * (version - 1)
        packages.write(account, str(uuid4()), dict(
            action="candidate", revision=revision, parent=version-1,
            requirements=[{"kind": "images", "role": "cover", "min": 1},
                          {"kind": "review", "value": "核对封面主体和标题是否一致", "rework": "更换封面后逐项复审"}],
            fields=dict(EMPTY, measurement=measurement, audience="读者", rules="如实记录", goal="复盘"),
        ))
        packages.write(account, str(uuid4()), dict(action="activate", revision=revision+1, version=version))

    def publication(number):
        pub = store.publish_operation(account, dict(
            operationId=str(number)*32, accountId=account, bindingGeneration=0, platform="douyin",
            observedAt="2025-02-02T09:00:00Z", workLink=f"https://www.douyin.com/video/12345{number}",
            deliveredTitle="原片", actualTitle=f"作品{number}",
        ))
        clock = PublicationTime(accountId=account, bindingGeneration=0, publicationId=pub["publicationId"],
                                publishedAt="2025-02-01T00:00:00Z", baseRevision=0, evidence="手工凭据")
        store.record_time(account, clock)
        return clock

    def queue():
        with directory.db() as db:
            active = policy(db, account)
        return project(Feedback(directory).calendar(account, reconciliation=True), 0, active)

    activate(1, "、".join(map(str, range(1, 28)))+" 小时，互动率")
    first = publication(1)
    before = queue()
    assert len(before["items"]) == 27
    last = before["items"][-1]
    assert last["hours"] == 27 and last["readings"][0]["metric"] == "engagement_rate"
    monkeypatch.setattr(feedback_observations, "selected_account", lambda *_: account)
    app = FastAPI()
    app.include_router(feedback_observations.routes(directory))
    client = TestClient(app)

    def save(task, number):
        return client.post("/api/feedback/observations",
                           params=dict(generation=0, reconciliationTask=task["taskId"]),
                           json=dict(accountId=account, scope="work", publicationId=task["publicationId"],
                                     eventId=str(number), revision=1, metric="engagement_rate",
                                     windowStart=task["windowStart"], windowEnd=task["windowEnd"],
                                     observedAt=task["windowEnd"], value=4, denominatorValue=number,
                                     source="manual", evidence="平台凭据")).raise_for_status().json()["report"]

    original = save(last, 50)
    assert original["result"]["denominator"] == 50
    before = queue()
    activate(2, "48 小时，阅读量、曝光量")
    assert queue()["items"] == before["items"]
    store.record_time(account, first.model_copy(update={"baseRevision": 1, "evidence": "补充依据"}))
    publication(2)
    combined = queue()
    assert combined["items"][:-1] == before["items"]
    assert combined["plans"][last["planId"]]["policyVersion"] == 1
    assert combined["plans"][combined["items"][-1]["planId"]]["metrics"] == ["impressions", "views"]
    assert combined["counts"] == {"pending": 27, "done": 1}
    assert save(combined["items"][23], 80)["result"]["denominator"] == 80
    assert queue()["counts"] == {"pending": 26, "done": 2}
    assert store.reproduce(account, original["reportId"])["report"] == original
