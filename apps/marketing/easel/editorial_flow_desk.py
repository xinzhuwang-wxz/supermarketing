"""An editor's scoped view of delivered originals and the separately imported editorial archive."""

from __future__ import annotations

from contextlib import ExitStack
import re

from fastapi import HTTPException

from .editorial_archive import EditorialArchive
from .editorial_archive_rules import FIELDS
from .editorial_flow_access import _ctx
from .editorial_flow_runtime import digest, home, owner, policy
from .file_lock import FileLock
from .harnesses.store import read_json
from .manuscripts import Manuscripts, Missing
from .recovery_fence import running_writer
from .skills_flow.graph import bounded, require
from .skills_flow.service import load


def _open(service, account, flow_id):
    ctx = _ctx(service, account, flow_id)
    with service.db() as db:
        flow = load(db, account, "flow", flow_id)
    access = policy(ctx)
    available = access.get("snapshots", [])
    require(len(available) == 1, "请先在采编节点授权本账号的采编归档", 403)
    snapshot = available[0]
    scope = (flow_id, account)

    def current():
        live = policy(ctx)
        if (
            service.account(account) == ctx["bindingGeneration"]
            and live.get("revision") == access.get("revision")
            and live.get("snapshots") == available
        ):
            return scope
        return None

    def editor():
        return "ui-" + digest([owner(ctx), service.session])[:20] if service.session and current() else None

    vault = EditorialArchive(service.root / "editorial-archive", scope, current, editor=editor)
    require(vault.summary()["snapshot"] == snapshot, "归档有更新，请重新选择并授权快照", 409)
    ctx.update(snapshot=snapshot, flowRevision=flow["revision"], grantRevision=access.get("revision", 0))
    return ctx, vault


def _version(key, label, title, paragraphs, eligible):
    return dict(key=key, label=label, title=title, paragraphs=paragraphs, eligible=bool(eligible))


def _current(ctx, ledger, store):
    for event, group in ledger.get("events", {}).items():
        for link in group["versions"]:
            mid = link["manuscriptId"]
            try:
                item = store.get(mid)
            except Missing:
                continue
            meta = item["metadata"]
            receipt = item.get("creationReceipt", {})
            if (
                item.get("source") != "Skills Flow"
                or meta.get("method") != "article"
                or meta.get("event") != event
                or any(receipt.get(k) != v or meta.get(k) != v for k, v in owner(ctx).items())
                or meta.get("reviewDigest") != link["reviewDigest"]
            ):
                continue
            variant = next(
                (
                    x
                    for x in item["variants"]
                    if x["id"] == link["variantId"]
                    and x["accountId"] == ctx["accountId"]
                    and x.get("editorialGeneration") == ctx["bindingGeneration"]
                ),
                None,
            )
            if not variant:
                continue
            versions = []
            for i, row in enumerate(meta["reviewHistory"], 1):
                draft, review = row["draft"], row["review"]
                versions.append(
                    _version(
                        f"review-{i}",
                        f"采编第 {i} 版",
                        draft["title"],
                        draft["paragraphs"]
                        + ([review["sourceFooter"]] if review.get("sourceFooter") else []),
                        review.get("passed") is True and not review.get("issues"),
                    )
                )
            if not versions:
                continue
            previous = versions[-1]
            if (previous["title"], "\n\n".join(previous["paragraphs"])) != (
                variant["title"],
                variant["body"],
            ):
                versions.append(
                    _version(
                        f"studio-{variant['revision']}",
                        "稿库当前版",
                        variant["title"],
                        variant["body"].split("\n\n"),
                        bool(variant.get("reviewedAt")),
                    )
                )
            yield dict(
                id="flow:" + mid,
                origin="flow",
                genre=meta.get("genre") or meta["column"],
                event=event,
                versions=versions,
                current=versions[-1]["key"],
                final=None,
                sample=None,
                studio=f"#/manuscripts/{mid}/{variant['id']}",
                studioRevision=variant["revision"],
                status=variant["status"],
                runId=meta["runId"],
            )


def _items(ctx, vault):
    history = vault.history()
    ledger = read_json(home(ctx) / "delivery.json")
    store = Manuscripts(ctx["app"].OUTPUTS_DIR)
    articles = list(_current(ctx, ledger, store))
    records = {r["id"]: r for r in articles}
    directives = {}
    for row in articles:
        row.update(stamp=digest(row), history=[])
        for version in row["versions"]:
            version.update(shelved=bool(row.get("archivedShelved")), notes={})
    for entry in history:
        choice = entry["decision"]
        if choice.get("bindingGeneration", ctx["bindingGeneration"]) != ctx["bindingGeneration"]:
            continue
        action = choice["op"]
        if action == "directive":
            key = choice["genre"], choice["field"]
            if choice["value"] is None:
                directives.pop(key, None)
            else:
                directives[key] = {k: choice[k] for k in ("genre", "field", "value")}
        article = records.get(choice.get("id"))
        if not article:
            continue
        version = choice.get("version", article["current"])
        selected = next((v for v in article["versions"] if v["key"] == version), None)
        if not selected:
            continue
        article["history"].append(
            {k: choice[k] for k in ("op", "version", "at", "value", "field") if k in choice}
        )
        if action in ("shelve", "reopen"):
            selected["shelved"] = action == "shelve"
        elif action == "finalize":
            article["final"] = version
        elif action == "article":
            selected["notes"][choice["field"]] = choice.get("value")
    topics = {}
    for row in articles:
        current = next(v for v in row["versions"] if v["key"] == row["current"])
        topics[row["event"]] = dict(id=row["event"], title=current["title"])
    return dict(
        owner=owner(ctx),
        revision=len(history),
        flowRevision=ctx["flowRevision"],
        snapshot=ctx["snapshot"],
        grantRevision=ctx["grantRevision"],
        columns=vault.columns(ctx["snapshot"]),
        subscriptions=[
            dict(key=key, name=source["name"])
            for key, source in policy(ctx).get("feeds", {}).items()
            if key.startswith("public-") and source.get("enabled") is True
        ],
        articles=articles,
        topics=list(topics.values()),
        directives=list(directives.values()),
    )


def catalog(service, account, flow):
    ctx, vault = _open(service, account, flow)
    result = _items(ctx, vault)
    require(service.account(account) == ctx["bindingGeneration"], "账号已变化", 403)
    return result


def decide(service, account, body):
    bounded(body)
    action = body.get("op")
    require(action in {"article", "directive", "shelve", "reopen", "finalize"}, "请选择编辑操作")
    fields = {
        "op",
        "flowId",
        "flowRevision",
        "grantRevision",
        "snapshot",
        "revision",
        "requestId",
        "id",
        "version",
        "stamp",
        "confirmed",
    }
    if action in {"article", "directive"}:
        fields.update(("field", "value"))
    require(
        set(body) == fields
        and body.get("confirmed") is True
        and isinstance(body.get("requestId"), str)
        and re.fullmatch(r"[\w.:-]{1,128}", body["requestId"]),
        "请明确确认本次操作和版本",
    )
    base = _ctx(service, account, body["flowId"])
    with running_writer(service.root), FileLock(home(base) / "access.lock"), ExitStack() as locks:
        ctx, vault = _open(service, account, body["flowId"])
        require(ctx["bindingGeneration"] == base["bindingGeneration"], "账号已换绑", 403)
        require(
            all(body[k] == ctx[k] for k in ("flowRevision", "grantRevision", "snapshot")),
            "流程或授权已变化，请刷新",
            409,
        )
        if isinstance(body["id"], str) and re.fullmatch(r"flow:[0-9a-f]{32}", body["id"]):
            store = Manuscripts(ctx["app"].OUTPUTS_DIR)
            locks.enter_context(FileLock(store.root / (body["id"][5:] + ".lock")))
        data = _items(ctx, vault)
        item = next((row for row in data["articles"] if row["id"] == body["id"]), None)
        require(item, "该稿件不属于当前账号和工作流", 403)
        version = next((v for v in item["versions"] if v["key"] == body["version"]), None)
        require(version and body["stamp"] == item["stamp"], "稿件版本已变化，请重新核对", 409)
        request = dict(
            op=action,
            request_id=body["requestId"],
            snapshot=body["snapshot"],
            revision=body["revision"],
            confirmed=True,
        )
        if action != "directive":
            request["id"] = item["id"]
        if action in {"article", "directive"}:
            value = body["value"]
            require(
                body["field"] in FIELDS
                and (value is None or isinstance(value, str) and 0 < len(value.strip()) <= 300),
                "请填写不超过 300 字的明确写作要求",
            )
            request.update(field=body["field"], value=value, genre=item["genre"])
        if action == "finalize":
            require(version["eligible"] and not version["shelved"], "请先重开稿件并选择已核实版本", 409)
        target = dict(
            origin=item["origin"],
            id=item["id"],
            version=version["key"],
            genre=item["genre"],
            bindingGeneration=ctx["bindingGeneration"],
            stamp=item["stamp"],
            explicitlyShared=action == "directive",
        )
        try:
            result = vault.decide(request, target=target)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
        return dict(revision=result["revision"], op=action, id=item["id"], version=version["key"])


def observe(service, account, body):
    """Compare supplied material locally without opening a model session or delivery operation."""
    from .editorial_flow import DEFAULTS, collect, pitch

    bounded(body)
    require(
        set(body) == {"flowId", "mode", "inputs"} and isinstance(body["inputs"], dict),
        "请选择查新范围并核对输入",
    )
    mode = body["mode"]
    require(mode in ("observe", "follow"), "查新范围无效")
    ctx, vault = _open(service, account, body["flowId"])
    ctx.update(source="ui", trial=True)
    config = dict(
        DEFAULTS, mode=mode, method="article", snapshot=ctx["snapshot"], model=policy(ctx)["models"][0]
    )
    inputs = body["inputs"]
    require(
        isinstance(inputs.get("stories", []), list) and isinstance(inputs.get("sources", []), list),
        "请核对来源",
    )
    require(
        all(isinstance(story, dict) for story in inputs.get("stories", []))
        and (inputs.get("sources") or any(story.get("sources") for story in inputs.get("stories", []))),
        "请先添加信息源或含来源的事件，再查新",
    )
    if mode == "follow":
        ids = {row["id"] for row in _items(ctx, vault)["topics"]}
        require(
            any(
                isinstance(story.get("follow"), str) and story["follow"] in ids
                for story in inputs.get("stories", [])
            ),
            "请选择已有选题",
        )
        require(
            all(not story.get("follow") or story["follow"] in ids for story in inputs["stories"]),
            "选题不属于当前栏目",
            403,
        )
    prepared = collect(ctx, {k: inputs[k] for k in ("stories", "sources") if k in inputs}, config)
    evaluation = pitch(ctx, prepared, config)
    require(service.account(account) == ctx["bindingGeneration"], "账号已变化", 403)
    results = []
    for card, decision in zip(evaluation["observations"], evaluation["decisions"], strict=True):
        results.append(
            dict(
                topic=card.get("topic") or card["sources"][0].get("title") or "未命名选题",
                decision=decision["decision"],
                sources=[
                    {
                        k: s.get(k)
                        for k in (
                            "title",
                            "url",
                            "author",
                            "text",
                            "published",
                            "checked",
                            "locator",
                            "visibility",
                        )
                    }
                    for s in card["sources"]
                ],
            )
        )
    return dict(mode=mode, stories=results, gaps=evaluation["gaps"], checkedAt=evaluation["checkedAt"])
