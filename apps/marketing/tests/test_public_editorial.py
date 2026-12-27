"""Offline checks of the bundled editorial adapters and optional platform support."""

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from easel import editorial_flow as flow
from easel import editorial_flow_access as access
from easel import editorial_flow_requirements as requirements
from easel import editorial_profiles as profiles
from easel import operating_accounts
from easel.channel_capabilities import action_status
from easel.editorial_archive import EditorialArchive
from easel.editorial_flow_chart import chart_source, series


def service(tmp_path, platform="wechat-oa"):
    accounts = SimpleNamespace(
        root=tmp_path,
        get=lambda _: dict(platform=platform, bindingGeneration=1, bound=False),
    )
    return SimpleNamespace(
        root=tmp_path,
        app=SimpleNamespace(OPERATING_ACCOUNTS=accounts, OUTPUTS_DIR=tmp_path),
        accounts=accounts,
        account=lambda _: 1,
    )


def test_installed_profiles(tmp_path):
    catalog = profiles.catalog(service(tmp_path), "account", None)
    assert not catalog["diagnostics"]
    assert [item["adapter"] for item in catalog["profiles"]] == ["brief", "article"]
    assert not profiles.catalog(service(tmp_path, "other"), "account", None)["profiles"]
    for item in catalog["profiles"]:
        cfg = dict(flow.DEFAULTS, method=item["adapter"], profileId=item["id"])
        flow.Collector.pin_config(cfg)
        assert cfg["generationProfile"] == item["release"]
        assert (
            profiles.intake_profile(item["source"], "wechat-oa", "article")["id"]
            == item["id"]
        )
        assert requirements.verify(cfg)


def test_isolated_plugin_and_archive(tmp_path, monkeypatch):
    local = tmp_path / "plugins"
    (local / "profiles").mkdir(parents=True)
    (local / "example").mkdir()
    row = dict(profiles.profile("article"), id="example", skills=["example"])
    (local / "profiles/example.json").write_text(json.dumps(row))
    monkeypatch.setattr(profiles, "ROOT", local)
    assert not profiles.catalog(service(tmp_path), "account", None)["profiles"]
    skill = local / "example/SKILL.md"
    skill.write_text("references/missing.md")
    assert not profiles.catalog(service(tmp_path), "account", None)["profiles"]
    skill.write_text("Version one")
    scope = ("flow", "account")
    archive = EditorialArchive(
        tmp_path / "archive", scope, lambda: scope, editor=lambda: "editor"
    )
    first = archive.import_profile("example")["snapshot"]
    assert archive.import_profile("example")["reused"]
    assert archive.columns(first)["enabled"] == ["example"]
    skill.write_text("Version two")
    with pytest.raises(ValueError):
        archive.import_profile("example")
    second = archive.import_profile("example", expected_snapshot=first)["snapshot"]
    assert second != first
    assert archive.verify(first)["skills"] == 1
    assert archive.skill("example", first) == {"SKILL.md": b"Version one"}
    assert archive.skill("example", second) == {"SKILL.md": b"Version two"}
    request = dict(
        op="directive",
        field="title",
        genre="news",
        value="Include date",
        request_id="note",
        confirmed=True,
        snapshot=second,
        revision=0,
    )
    assert archive.decide(request) == archive.decide(request)
    assert not archive.preferences("news", revision=0)
    assert archive.preferences("news")[0]["value"] == "Include date"
    assert not archive.preferences("other")
    scope = None
    with pytest.raises(PermissionError):
        archive.summary()


def test_import_requires_separate_authorization(tmp_path, monkeypatch):
    api = service(tmp_path)
    ctx = dict(app=api.app, accountId="account", flowId="flow", bindingGeneration=1)
    monkeypatch.setattr(access, "_ctx", lambda *_: ctx)
    monkeypatch.setattr(access, "models", lambda: [])
    body = dict(
        action="import",
        profileId="article",
        flowId="flow",
        revision=0,
        requestId="import",
        expectedSnapshot=None,
    )
    assert access.command(api, "account", body) == dict(revision=1, active=None)
    assert access.command(api, "account", body)["revision"] == 1
    catalog = access.catalog(api, "account", "flow")
    assert not catalog["models"]
    snapshot = catalog["snapshots"][0]
    assert snapshot["profileId"] == "article"
    with pytest.raises(HTTPException):
        access.command(
            api,
            "account",
            dict(
                action="enable",
                flowId="flow",
                requestId="grant",
                revision=1,
                snapshot=snapshot["id"],
                model="absent",
            ),
        )


@pytest.mark.parametrize("origin", ["ui", "schedule"])
def test_brief_preview_without_model(tmp_path, origin):
    app = service(tmp_path).app
    ctx = dict(
        app=app,
        accountId="",
        bindingGeneration=0,
        flowId="flow",
        version=1,
        source=origin,
        trial=True,
        runId="preview",
        actionId="test",
    )
    config = dict(flow.DEFAULTS)
    flow.Collector.pin_config(config)
    source = dict(
        url="https://example.org/report",
        title="开放时间",
        author="场馆",
        role="官方",
        text="场馆周末开放。",
        locator="公告",
        published="2024-01-01T12:00:00Z",
    )
    data = dict(sources=[source])
    for plugin in flow.plugins():
        data = plugin.preview(
            ctx, data, config if plugin.kind == "editorial.collect" else {}
        )
    result = data["editorial"]
    assert result["preview"] and not result["created"]
    assert result["qualified"] == 1
    assert source["url"] in result["approved"][0]["sourceFooter"]
    assert result["approved"][0]["draft"]["paragraphs"] == [source["text"]]


def test_chart_keeps_original_total_and_categories():
    sources = [dict(text="本月收到50份，纸质17份，电子33份。")]
    chart = dict(series(sources[0]["text"])[0], source=0)
    subset = dict(chart, points=chart["points"][1:])
    assert chart_source(subset, sources) == sources[0]
    with pytest.raises(ValueError):
        chart_source(dict(subset, denominator=33), sources)
    with pytest.raises(ValueError):
        chart_source(
            dict(
                chart,
                points=[dict(label="纸质", value=33), dict(label="电子", value=17)],
            ),
            sources,
        )


def test_manual_platform_retains_scoped_statistics_and_simulation():
    actions = ["identity", "login", "publish", "collect"]
    assert operating_accounts.available_actions(
        "douyin", "authentication", actions
    ) == ["collect"]
    assert (
        operating_accounts.available_actions("douyin", "simulation", actions) == actions
    )
    for action in ("submit", "identity"):
        assert (
            action_status(
                action, "douyin", True, "valid", "authentication", actions, True, []
            )[0]
            == "unsupported"
        )
    assert (
        action_status(
            "manual_export", "douyin", True, "valid", "authentication", [], False, []
        )[0]
        == "local"
    )


@pytest.mark.parametrize("summary", ["周末对外开放。", ""])
def test_article_gate_and_replay(tmp_path, monkeypatch, summary):
    """Simulate the model boundary only. Keep local permissions, journals and review enabled."""
    from easel import editorial_flow_runtime as runtime
    from easel.harnesses.store import write_json

    api = service(tmp_path)
    route = "supermarketing-local/example"
    scope = dict(app=api.app, accountId="account", flowId="flow", bindingGeneration=1)
    monkeypatch.setattr(access, "_ctx", lambda *_: scope)
    monkeypatch.setattr(access, "models", lambda: [route])
    access.command(
        api,
        "account",
        dict(
            action="import",
            profileId="article",
            flowId="flow",
            revision=0,
            requestId="import",
            expectedSnapshot=None,
        ),
    )
    snapshot = access.catalog(api, "account", "flow")["snapshots"][0]["id"]
    access.command(
        api,
        "account",
        dict(
            action="enable",
            flowId="flow",
            requestId="grant",
            revision=1,
            snapshot=snapshot,
            model=route,
        ),
    )
    package = dict(version=1, fields={}, readiness=dict(ready=True, issues=[]))
    monkeypatch.setattr(
        requirements.AccountPackages,
        "generation_context",
        lambda *_: dict(
            platform="wechat-oa",
            account_id="account",
            binding_generation=1,
            package=package,
        ),
    )
    phases = []
    source = dict(
        url="https://example.org/notice",
        title="开放时间",
        author="场馆",
        role="官方",
        text="场馆周末对外开放。",
        locator="公告",
        published="2024-01-01T12:00:00Z",
    )

    async def answer(ctx, config, stage, prompt, identity, journal):
        phases.append(stage)
        assert "主题文章" in prompt
        result = {
            "pitch": dict(decision="写", reason="已核对公告", genre="公告"),
            "write": dict(
                title=source["title"],
                paragraphs=[source["text"]],
                refs=[[0]],
                titleRefs=[0],
                summary=summary,
                labels=[],
                tags="",
            ),
            "review": dict(passed=True, reason="与原文一致", issues=[]),
        }[stage]
        raw = json.dumps(dict(result, inputCheck=prompt.splitlines()[0].split("=")[1]))
        write_json(
            journal.with_suffix(".window"),
            dict(
                rejected=False,
                response=runtime.digest(raw),
                request=dict(
                    prompt=runtime.digest(prompt),
                    endpoint=runtime.model_endpoint(route),
                    requestId=identity,
                ),
            ),
        )
        return raw

    monkeypatch.setattr(runtime, "_request", answer)
    config = dict(
        flow.DEFAULTS,
        method="article",
        profileId="article",
        snapshot=snapshot,
        model=route,
    )
    flow.Collector.pin_config(config)
    ctx = dict(
        scope, trial=False, source="ui", runId="run", version=1, guard=lambda: None
    )
    data = dict(sources=[source])
    for plugin in list(flow.plugins())[:-1]:
        ctx.update(actionId=plugin.kind)
        args = ctx, data, config if plugin.kind == "editorial.collect" else {}
        data = plugin.run(*args)
        assert plugin.run(*args) == data
    review = data["editorial"]
    if summary:
        assert phases == ["pitch", "write", "review"]
        assert review["qualified"] == 1
        assert source["url"] in review["approved"][0]["sourceFooter"]
    else:
        assert "review" not in phases
        assert review["qualified"] == 0 and review["returned"]
    access.command(
        api,
        "account",
        dict(action="revoke", flowId="flow", requestId="revoke", revision=2),
    )
    with pytest.raises(ValueError):
        runtime.archive(ctx, config)


def test_proxy_defaults_are_loopback_only(tmp_path, monkeypatch):
    from easel import runtime_env
    from easel.commands import ping

    monkeypatch.setattr(ping, "PROJECT_ROOT", tmp_path)
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    expected = "localhost,127.0.0.1,::1"
    assert ping._proxy_env()["no_proxy"] == expected
    assert runtime_env.cli_proxy_environment(tmp_path)["no_proxy"] == expected
    monkeypatch.setenv("no_proxy", "example.org")
    assert runtime_env.cli_proxy_environment(tmp_path)["no_proxy"] == "example.org"


def test_disabled_remote_route_has_no_billing(monkeypatch):
    from easel import editorial_flow_runtime as runtime

    monkeypatch.delenv("SUPERMARKETING_EDITORIAL_ARK_MODEL", raising=False)
    assert runtime._ark_route() is None
    assert "billing" not in flow._freeze(flow.DEFAULTS)
    monkeypatch.setenv(
        "SUPERMARKETING_EDITORIAL_ARK_MODEL", "supermarketing-example/model"
    )
    assert runtime._ark_route() == "supermarketing-example/model"
    monkeypatch.setenv("SUPERMARKETING_EDITORIAL_ARK_MODEL", "https://example.org")
    assert runtime._ark_route() is None


def test_brief_commits_once_to_local_review(tmp_path):
    from easel.manuscript_policy import writer

    api = service(tmp_path)
    desk = writer(api.accounts, tmp_path, check_outputs=lambda: None)
    ctx = dict(
        app=api.app,
        accountId="",
        bindingGeneration=None,
        flowId="example",
        version=1,
        source="ui",
        trial=False,
        runId="run",
        guard=lambda: None,
        editorial_writer=lambda: desk,
    )
    config = dict(flow.DEFAULTS)
    flow.Collector.pin_config(config)
    source = dict(
        url="https://example.org/news",
        title="开放时间",
        author="场馆管理处",
        role="官方",
        text="场馆周末开放。",
        locator="公告",
        published="2024-01-01T12:00:00Z",
    )
    data = dict(sources=[source])
    for plugin in flow.plugins():
        ctx.update(actionId=plugin.kind)
        args = ctx, data, config if plugin.kind == "editorial.collect" else {}
        data = plugin.run(*args)
        assert plugin.run(*args) == data
    assert data["created"] == 1
    drafts = desk.store().list()
    assert len(drafts) == 1
    assert source["url"] in drafts[0]["body"]
    assert drafts[0]["variants"][0]["status"] == "draft"


def test_local_binding_does_not_enable_a_missing_publisher(tmp_path, monkeypatch):
    from easel.manual_deliveries import manual_target

    monkeypatch.setenv("SUPERMARKETING_OPERATIONS_DIR", str(tmp_path))
    directory = operating_accounts.AccountDirectory(None)
    grant = dict(
        platform="douyin",
        mode="authentication",
        subject="123",
        expires=4102444800,
        actions=["identity", "login", "publish", "collect"],
    )
    monkeypatch.setattr(directory, "_grants", lambda: {"sample": grant})
    platforms = {"douyin": {}}
    created = directory.command(
        "add",
        dict(action="create", platform="douyin", displayName="Example"),
        platforms,
    )
    key = created["accountId"]
    bound = directory.command(
        "bind",
        dict(
            action="bind",
            accountId=key,
            generation=0,
            revision=created["revision"],
            grantId="sample",
        ),
        platforms,
    )
    generation = bound["bindingGeneration"]
    assert directory.binding_status(key, generation, external=True)["actions"] == [
        "collect"
    ]
    assert directory.resolve(key, generation, "collect").subject == grant["subject"]
    for action in ("identity", "login", "publish"):
        with pytest.raises(HTTPException):
            directory.resolve(key, generation, action)
    with manual_target(directory, key) as target:
        assert target["accountId"] == key


def test_public_charts_merge_duplicate_links():
    from easel.trends.tech_daily import rank_items

    item = dict(title="Schedule update", url="https://example.org/report", rank=2)
    earlier = dict(title="New catalogue", url="https://example.org/catalogue", rank=1)
    ranked = rank_items(
        [dict(id="one", items=[earlier, item]), dict(id="two", items=[item])]
    )
    assert [entry["source_count"] for entry in ranked] == [2, 1]
    assert ranked[0]["url"] == item["url"]


def test_no_automatic_feed_or_topic(monkeypatch):
    monkeypatch.setattr(flow.runtime, "feed", lambda *_: pytest.fail("unexpected read"))
    ctx = dict(source="ui", trial=False)
    empty = flow.collect(ctx, {}, flow.DEFAULTS)
    assert empty["cards"] == [] and "公开来源" in empty["zeroReason"]
    source = dict(
        title="场馆公告",
        url="https://example.org/notice",
        role="官方",
        author="场馆",
        published="2024-01-01T12:00:00Z",
        locator="公告",
        text="今日开放。",
    )
    cards = flow.collect(
        ctx, dict(sources=[source]), dict(flow.DEFAULTS, mode="observe")
    )["cards"]
    assert len(cards) == 1 and cards[0]["sources"][0]["url"] == source["url"]
    assert not flow.collect(
        ctx, dict(sources=[source]), dict(flow.DEFAULTS, mode="follow")
    )["cards"]


def _rss(count):
    items = "".join(
        f"<item><title>Item {i}</title><link>https://example.org/{i}</link></item>"
        for i in range(count)
    )
    return f"<rss><channel>{items}</channel></rss>".encode()


def test_selected_subscription_coverage():
    from easel import editorial_flow_charts_daily as charts
    from easel.editorial_flow_feeds import definition

    calls = []

    def fetch(url):
        calls.append(url)
        if url == definition("C002")["url"]:
            raise TimeoutError
        return _rss(12)

    with pytest.raises(HTTPException):
        charts._collect(lambda: None, fetch, [])
    assert not calls
    result = charts._collect(lambda: None, fetch, ["C001"])
    assert calls == [definition("C001")["url"]]
    assert result["complete"] and len(result["items"]) == 12
    partial = charts._collect(lambda: None, fetch, ["C002", "C001"])
    assert partial["coverage"] == dict(expected=2, fresh=1, failed=1)
    assert not partial["complete"] and len(partial["items"]) == 12
    assert partial["sources"][0]["error"]
    one = charts._collect(lambda: None, lambda _: _rss(1), ["C001"])
    assert one["complete"] and len(one["items"]) == 1


def test_scoped_subscription_receipt(tmp_path, monkeypatch):
    from contextlib import nullcontext

    from easel import editorial_flow_charts_daily as charts
    from easel import editorial_flow_feeds as feeds

    api = service(tmp_path)
    api.db = nullcontext
    scope = dict(
        flowId="flow",
        bindingGeneration=1,
        flowRevision=2,
        grantRevision=3,
        snapshot="a" * 64,
    )
    ctx = dict(scope, app=api.app, accountId="account")
    source = feeds.definition("C001")
    key = "public-C001-" + source["version"][:12] + "-" + "b" * 16
    grant = dict(source, enabled=True)
    policy = dict(feeds={key: grant}, revision=3, snapshots=[scope["snapshot"]])
    calls = []
    monkeypatch.setattr(charts, "_scope", lambda *_: ctx)
    monkeypatch.setattr(charts, "load", lambda *_: {"revision": 2})
    monkeypatch.setattr(charts, "policy", lambda _: policy)
    monkeypatch.setattr(feeds, "policy", lambda _: policy)
    monkeypatch.setattr(charts, "offline_enabled", lambda: False)
    monkeypatch.setattr(
        charts, "_public_bytes", lambda url: calls.append(url) or _rss(1)
    )
    base = dict(scope, version=1, requestId="choice")
    body = dict(base, action="check", confirmed=True)
    for keys in ([], [key, key], ["https://example.org"], ["public-unknown"]):
        with pytest.raises(HTTPException):
            charts.command(api, "account", dict(body, sourceKeys=keys))
    assert not calls
    selected = dict(body, sourceKeys=[key])
    first = charts.command(api, "account", selected)
    assert first == charts.command(api, "account", selected)
    assert first == charts.command(api, "account", dict(base, action="readRequest"))
    with pytest.raises(HTTPException) as conflict:
        charts.command(api, "account", dict(body, sourceKeys=["other"]))
    assert conflict.value.status_code == 409
    grant["enabled"] = False
    with pytest.raises(HTTPException) as revoked:
        charts.command(api, "account", dict(selected, requestId="next"))
    assert revoked.value.status_code == 403
    assert calls == [source["url"]]
