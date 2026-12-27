"""Research projections keep import identities and never promote unavailable text."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from easel import marketing_signals

BASE = "/api/marketing-signals"
TIME = "2026-10-25T08:00:00Z"
SAMPLE = dict(
    question="如何开启",
    event="新入口",
    window="本周",
    kind="报道",
    access="原文",
    fetched=TIME,
    reason="核对入口",
)


@pytest.fixture
def client(tmp_path):
    app = FastAPI()
    app.include_router(
        marketing_signals.routes(
            tmp_path, lambda: [], None, lambda req: req.headers.get("viewer")
        )
    )
    return TestClient(app)


def send(client, origin, revision=1, evidence="新入口", gap="", **research):
    return client.post(
        BASE + "/ingest",
        json=dict(
            source="import",
            revision=revision,
            observed=TIME,
            evidence=evidence,
            gap=gap,
            sourceDescription=origin,
            research={**SAMPLE, **research},
        ),
    )


def topic(client, **versions):
    return client.post(
        BASE + "/research/topic",
        json=dict(
            accountId="", bindingGeneration=0, versions=versions, angle="操作指南"
        ),
    )


def test_sources_and_revisions(client):
    first = send(client, "公告").json()["id"]
    assert send(client, "公告").json() == dict(id=first, duplicate=True)
    assert send(client, "公告", evidence="冲突").status_code == 409
    assert send(client, "公告", 3, "正式更正").json()["id"] == first
    assert send(client, "公告", 2, "迟补").json()["id"] == first
    other = send(client, "通讯社", evidence="正式更正").json()["id"]
    assert first != other
    assert topic(client, **{first: 1}).status_code == 409
    assert "正式更正" in topic(client, **{first: 3}).json()["note"]
    entries = client.get(f"{BASE}/{first}/events").json()["events"]
    assert entries[1]["arrivals"][0]["kind"] == "late"
    assert client.get(BASE, headers={"viewer": "elsewhere"}).json()["signals"] == []
    assert send(client, "公告", kind="竞品广告").status_code == 422


def test_merge_comparison_and_exclusions(client):
    assert send(client, "缺件", access="详情受限").status_code == 422
    excluded = send(
        client, "缺件", access="详情受限", gap="无权限", evidence="受限线索"
    ).json()["id"]
    empty = send(client, "检索范围", access="空结果", gap="未命中").json()["id"]
    assert topic(client, **{excluded: 1, empty: 1}).status_code == 422
    skipped = send(
        client, "过期", skip=True, reason="已失效", evidence="不再适用"
    ).json()["id"]
    rows = [
        send(
            client,
            name,
            kind=name,
            opening="开头",
            action="试用",
            shots="长镜头",
            metrics="未知",
        ).json()["id"]
        for name in ("竞品广告", "竞品自然内容", "报道", "访谈", "读者提问")
    ]
    ids = dict.fromkeys([*rows, excluded, empty, skipped], 1)
    result = topic(client, **ids).json()
    assert topic(client, **dict(reversed(list(ids.items())))).json() == result
    assert all(
        text in result["note"]
        for text in ("已失效", "长镜头", "无权限", "竞品广告", "竞品自然内容", *rows)
    )
    assert all(text not in result["note"] for text in ("不再适用", "受限线索"))
    other = send(client, "通讯社", window="下一周").json()["id"]
    assert topic(client, **{**ids, other: 1}).status_code == 409


def test_research_scoped_to_binding_and_original_target(tmp_path):
    from types import SimpleNamespace

    account = {"generation": 2}
    directory = SimpleNamespace(
        get=lambda viewer: {"bindingGeneration": account["generation"]}
    )
    app = FastAPI()
    app.include_router(
        marketing_signals.routes(
            tmp_path,
            lambda: [{"id": "demo", "title": "教学版"}],
            None,
            lambda req: "school",
            directory=directory,
        )
    )
    client = TestClient(app)
    owner = {"accountId": "school", "bindingGeneration": 2}
    payload = dict(
        **owner,
        source="import",
        revision=1,
        observed=TIME,
        evidence="首段\n\n第二段",
        sourceDescription="公告",
        research=SAMPLE,
    )
    sid = client.post(BASE + "/ingest", json=payload).raise_for_status().json()["id"]
    cid = (
        client.post(
            BASE + "/campaigns",
            json=dict(
                **owner,
                idea="demo",
                goal="教学",
                budget_cents=0,
                deadline="2030-12-27T08:00:00Z",
                success="完成",
            ),
        )
        .raise_for_status()
        .json()["id"]
    )
    client.post(f"{BASE}/{sid}/resolve", json=dict(campaign=cid)).raise_for_status()
    assert client.post(BASE + "/ingest", json=payload).json()["duplicate"]
    sample = client.get(BASE).json()["signals"][0]
    assert sample["campaign"] == cid and sample["revisions"][0]["paragraphs"] == [1, 3]
    account["generation"] = 3
    assert client.get(BASE).json()["signals"] == []
    assert client.post(BASE + "/ingest", json=payload).status_code == 409
    assert (
        client.post(
            BASE + "/research/topic",
            json=dict(**owner, angle="教学", versions={sid: 1}),
        ).status_code
        == 409
    )
