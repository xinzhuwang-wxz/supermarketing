"""Per-binding, per-flow improvement ledger sharing the workflow's serialized write boundary."""

import json
import os
import re
import time

from fastapi import HTTPException

from . import rsi_monitor, rsi_publication
from .feedback_observations import now
from .manuscripts import Manuscripts, Missing
from .recovery_fence import running_writer
from .rsi_evaluation import (
    DEFAULTS,
    DAYS,
    OPTIONS,
    canonical,
    evaluate,
    freeze,
    number,
    settings,
    text,
)
from .rsi_methods import abstract_plugin, execute, snapshot as method_snapshot, verify as verify_method
from .skills_flow import FlowService, Plugin
from .skills_flow.graph import bounded, digest, ident, require
from .skills_flow.service import load, save, uid, version_of


def apply_editorial(ctx, draft):
    policy = ctx.get("policy")
    if not policy:
        return draft
    version = policy.get("objectVersion") or method_snapshot(policy["key"])
    title, paragraphs = execute(draft["title"], draft["paragraphs"], version)
    return dict(draft, title=title, paragraphs=paragraphs)


def ledger(db, account, generation, snapshot):
    scope = dict(
        accountId=account,
        bindingGeneration=generation,
        flowId=snapshot["flowId"],
        version=snapshot["version"],
        flowDigest=snapshot["digest"],
    )
    key = digest(scope)
    row = db.execute(
        "SELECT body FROM objects WHERE account=? AND kind='rsi' AND id=?", (account, key)
    ).fetchone()
    if row:
        result = json.loads(row[0])
        require(result["scope"] == scope, "试用归属发生变化，请核对原始记录", 409)
        for row in result["proposals"]:
            verify(result, row, row["digest"])
            require(
                all(e["digest"] == row["digest"] for e in row["events"]), "提案摘要与原审批记录不一致", 409
            )
        return result
    return dict(
        id=key,
        scope=scope,
        feedback=[],
        experiments=[],
        proposals=[],
        settings=DEFAULTS,
        active="",
        revision=0,
    )


def record(row, action, actor, reason, state):
    row.update(state=state, reason=reason)
    row["events"].append(dict(action=action, actor=actor, at=now(), reason=reason, digest=row["digest"]))


def item(items, key):
    result = next((r for r in items if r["id"] == key), None)
    require(result, "当前账号和流程版本没有此记录", 404)
    return result


def verify(data, row, expected):
    require(
        row["digest"] == expected == digest(row["frozen"])
        and row["frozen"]["scope"] == data["scope"]
        and row["frozen"]["id"] == row["id"],
        "内容或摘要已变化，请另提新版本",
        409,
    )


def independent(row, session, reviewer):
    require(
        session and session != row["session"] and canonical(reviewer) != canonical(row["frozen"]["author"]),
        "请由另一会话中的独立具名编辑复核",
        403,
    )


def recent(data):
    return rsi_monitor.baseline_entries(data, time.time() - DAYS * 86400)


def audit_feedback(data, selected):
    rehearsals = {item["runId"] for item in data["feedback"] if item["classification"] == "synthetic"}
    for entry in data["feedback"]:
        current = selected.get(entry["runId"])
        if entry["revoked"]:
            status = "revoked"
        elif entry["runId"] in rehearsals:
            status = "synthetic"
        elif entry["kind"] == "reader" or entry["classification"] != "operational":
            status = "unverified"
        elif not current:
            status = "expired"
        elif current["id"] == entry["id"]:
            status = "included"
        else:
            status = "superseded"
        yield dict(entry, baselineStatus=status, currentFeedbackId=current["id"] if current else None)


def pending_cost(run):
    """A manual grade cannot settle an unknown charge in the original execution ledger."""
    return any(step.get("cost") is None for step in run["steps"])


def release_manifest(snapshot, data, payload):
    # Pin identities, never inline prompts, credentials or runtime inputs.
    nodes = [
        dict(nodeId=node_id, kind=pin["kind"], version=pin["version"],
             declaration=pin["declaration"], configDigest=digest(pin["config"]),
             dependencyDigest=digest(pin["frozen"]))
        for node_id, pin in sorted(snapshot["nodes"].items())
    ]
    manifest = dict(
        scope=data["scope"], grantRevision=data["revision"], baseRevision=data.get("releaseRevision", 0),
        nodes=nodes, datasets=snapshot["datasets"], methodDigest=payload["objectVersion"]["digest"],
        standardDigest=payload["admission"]["standardDigest"], sampleDigest=payload["admission"]["sampleDigest"],
        rollback="original",
    )
    return dict(manifest, digest=digest(manifest))


def admission_block(db, data, row):
    frozen = row["frozen"]
    release = frozen.get("release")
    if release and row["state"] != "active" and release["baseRevision"] != data.get("releaseRevision", 0):
        return "已有其他候选切换过生效版本，请对照当前基线重新冻结"
    try:
        verify_method(frozen["objectVersion"])
    except HTTPException:
        return "本机方法或依赖版本已变化，已保留原评测，请重新冻结"
    if not frozen.get("admission"):
        return ""
    if frozen.get("research"):
        issue = rsi_publication.issue(db, data["scope"], frozen["research"])
        if issue:
            return issue
    issue = rsi_monitor.evidence_issue(db, data, row, measured_unit)
    if issue:
        return issue
    regressions = rsi_monitor.regressions(row["review"]["metrics"], frozen["admission"]["dimensions"])
    if regressions:
        return rsi_monitor.first_regression(regressions)
    cap = frozen["standard"]["settings"]["budgetFen"]
    if cap and row["review"]["metrics"]["spentFen"] >= cap:
        return "盲评已耗尽冻结预算，请重新核对预算和试验范围"
    return ""


def refresh_usage(db, data, row):
    usage = rsi_monitor.trial_usage(db, data, row)
    row.update(usage=usage, runs={r["runId"]:r["status"] for r in usage["rows"]},
               failedRuns=[r["runId"] for r in usage["rows"] if r["failed"]],
               unsettledRuns=[r["runId"] for r in usage["rows"] if r["executionFen"] is None])
    return usage


def eligible(row):
    return (
        row["frozen"]["classification"] == "measured" or os.environ.get("SUPERMARKETING_RUN_FIXTURES") == "1"
    )


def stop(data, row, reason):
    record(row, "stop", "系统", reason, "rolled_back")
    data["active"] = ""
    data["releaseRevision"] = data.get("releaseRevision", 0) + 1


def reconcile(db, data):
    if not data["active"]:
        return
    row = item(data["experiments"], data["active"])
    verify(data, row, row["digest"])
    frozen = row["frozen"]
    config = frozen["standard"]["settings"]
    require(
        row["state"] == "active"
        and row.get("reviewDigest") == digest(row["review"])
        and row["review"]["digest"] == row["digest"]
        and row["review"]["state"] == "passed",
        "独审凭证无效，请核对原版本",
        409,
    )
    usage = refresh_usage(db, data, row)
    if not eligible(row) or data["settings"] != config or data["revision"] != frozen["revision"]:
        stop(data, row, "已撤销范围或隔离环境变化")
    else:
        issue = rsi_monitor.usage_issue(row, usage) or admission_block(db, data, row)
        if issue:
            stop(data, row, issue)
    if not data["active"]:
        save(db, data["scope"]["accountId"], "rsi", data)


def freeze_policy(app, account_id, flow_id, version):
    """Standalone callers own a write transaction. New runs pass their own transaction below."""
    if not account_id or not version:
        return {}
    service = FlowService(app, plugins=[])
    generation = service.account(account_id)
    with running_writer(service.root), service.db() as db:
        db.execute("BEGIN IMMEDIATE")
        return freeze_in_transaction(db, account_id, generation, flow_id, version)


def freeze_in_transaction(db, account_id, generation, flow_id, version):
    if not account_id or not version:
        return {}
    flow = load(db, account_id, "flow", flow_id)
    if flow["activeVersion"] != version:
        return {}
    snapshot = version_of(flow, version)
    data = ledger(db, account_id, generation, snapshot)
    reconcile(db, data)
    if not data["active"]:
        return {}
    row = item(data["experiments"], data["active"])
    frozen = row["frozen"]
    verify_method(frozen["objectVersion"])
    return dict(
        data["scope"],
        objectVersion=frozen["objectVersion"],
        id=row["id"],
        key=frozen["key"],
        level=frozen["level"],
        digest=row["digest"],
        reviewDigest=row["reviewDigest"],
        classification=frozen["classification"],
        standardVersion=frozen["standard"]["version"],
        **({"admission": frozen["admission"]} if "admission" in frozen else {}),
        **({"release": frozen["release"], "releaseRevision": row["releaseRevision"]} if "release" in frozen else {}),
        rollback="original",
    )


def scoped_run(db, scope, key):
    run = load(db, scope["accountId"], "run", key)
    require(
        not run["trial"]
        and run["status"] == "completed"
        and run["bindingGeneration"] == scope["bindingGeneration"]
        and run["snapshot"]["digest"] == scope["flowDigest"]
        and run["flowId"] == scope["flowId"],
        "请使用本账号、当前绑定和流程版本的已完成正式轮次",
        403,
    )
    return run


def synthetic_run(data, run):
    # A revoked assessment leaves the original run's rehearsal classification intact.
    return any(p.get("classification") == "synthetic" for p in run.get("policies", {}).values()) or any(
        entry["runId"] == run["id"] and entry["classification"] == "synthetic" for entry in data["feedback"]
    )


def measured_unit(db, data, key):
    scope = data["scope"]
    run = scoped_run(db, scope, key)
    require(not synthetic_run(data, run), "合成演练轮次不能用于实测校准或留出")
    require(
        time.time() - DAYS * 86400 <= run["createdAt"] <= time.time()
        and not any(run.get("policies", {}).values()),
        "请使用近 30 天未试用改进的原始运行",
    )
    sources = []
    for step in run["steps"]:
        if step["flowId"] != scope["flowId"] or step["status"] != "completed":
            continue
        kind = run["snapshot"]["nodes"][step["nodeId"]]["kind"]
        out = step["output"]
        if kind == "copy.text":
            sources.append(
                dict(
                    title=out["title"],
                    body=out["body"],
                    condition=dict(node=step["nodeId"], model="copy.text"),
                )
            )
        elif kind == "editorial.write":
            for article in out["editorial"]["drafts"]:
                story, draft = article["story"], article["draft"]
                material = "\n".join(s["text"] for s in story["sources"])
                sources.append(
                    dict(
                        title=draft["title"],
                        condition=dict(node=step["nodeId"], **out["editorial"]["config"]),
                        body="\n\n".join(draft["paragraphs"]),
                        paragraphs=draft["paragraphs"],
                        event=story["event"],
                        material=material,
                        sourceHashes=[canonical(s[k]) for s in story["sources"] for k in ("origin", "text")],
                    )
                )
    require(len(sources) == 1 and sources[0]["body"].strip(), "每次运行须有唯一的文案或采编初稿")
    return dict(
        sources[0],
        runId=key,
        createdAt=run["createdAt"],
        originalDigest=run["inputDigest"],
        costPending=pending_cost(run),
    )


def edit_trace(app, run):
    """Record digest and revision deltas only for drafts created by this run."""
    edits = []
    for step in run["steps"]:
        if step["flowId"] != run["flowId"]:
            continue
        kind = run["snapshot"]["nodes"][step["nodeId"]]["kind"]
        if kind not in ("manuscript.draft", "editorial.deliver"):
            continue
        output = step["output"]
        for receipt in output.get("receipts", [output]):
            if not receipt.get("manuscriptId") or receipt.get("reused"):
                continue
            try:
                original = Manuscripts(app.OUTPUTS_DIR).get(receipt["manuscriptId"])
            except (Missing, OSError):
                require(False, "关联稿件缺失，请先恢复原记录", 409)
            metadata = original["metadata"]
            require(
                all(metadata.get(k) == run[k] for k in ("accountId", "bindingGeneration", "flowId"))
                and metadata.get("runId") == run["id"],
                "稿件与反馈轮次不一致",
                409,
            )
            variant = item(original["variants"], receipt["variantId"])
            require(variant["accountId"] == run["accountId"], "平台版本归属不符", 409)
            diff = {
                name: dict(before=digest(original.get(name)), after=digest(variant.get(name)))
                for name in ("title", "body", "media")
                if original.get(name) != variant.get(name)
            }
            edits.append(
                dict(
                    manuscriptId=original["id"],
                    variantId=variant["id"],
                    revision=variant["revision"],
                    sourceVersion=original["sourceVersion"],
                    column=metadata.get("column", ""),
                    diff=diff,
                )
            )
    return edits


def feedback(db, data, body, app):
    run = scoped_run(db, data["scope"], body.get("runId"))
    kind = body.get("kind")
    require(
        kind in ("edit", "reject", "reader", "incident", "adopt") and "costFen" in body,
        "请核对反馈类型和费用",
    )
    cost = body["costFen"]
    if cost is not None:
        number(cost)
    if pending_cost(run):
        cost = None
    policies = run.get("policies", {})
    policy = policies.get(data["scope"]["flowDigest"], {}).get("id", "")
    locked = synthetic_run(data, run)
    origin = body.get("classification", "synthetic" if locked else "operational")
    require(origin in ("operational", "synthetic"), "请选择经营实测或合成演练")
    require(not locked or origin == "synthetic", "合成演练轮次不能转为经营实测", 409)
    entry = dict(
        id=uid(),
        at=now(),
        kind=kind,
        note=text(body, "note"),
        source=text(body, "source"),
        costFen=cost,
        reportedCostFen=body["costFen"],
        runId=run["id"],
        revoked=False,
        policyId=policy,
        policyIds=[p["id"] for p in policies.values() if p.get("id")],
        version=run["version"],
        inputDigest=run["inputDigest"],
        outputDigest=digest(run["output"]),
        materials=[dict(action=s["actionId"], inputDigest=digest(s["inputs"])) for s in run["steps"]],
        drafts=edit_trace(app, run),
        classification="unverified" if kind == "reader" and origin == "operational" else origin,
    )
    if body.get("quality") is not None:
        require(policy and kind != "reader", "请选本流程的试用轮次和编辑反馈")
        row = item(data["experiments"], policy)
        require(row["frozen"].get("admission"), "该历史版本未冻结试用分项标准")
        rsi_monitor.quality(row, entry, body["quality"])
    data["feedback"].insert(0, entry)


def activate(db, data, row, reason):
    frozen = row["frozen"]
    require(
        row["state"] == "passed" and not data["active"] and eligible(row),
        "仅通过独审且未在试用的合格版本可启用",
        409,
    )
    require(
        frozen["revision"] == data["revision"]
        and frozen["standard"]["settings"] == data["settings"]
        and frozen["level"] in data["settings"]["allowed"],
        "实验授权已变更，请重新冻结",
        403,
    )
    require(
        row["reviewDigest"] == digest(row["review"])
        and row["review"]["state"] == "passed"
        and row["review"]["digest"] == row["digest"],
        "独审记录已变化",
        409,
    )
    blocked = admission_block(db, data, row)
    require(not blocked, blocked, 409)
    verify_method(frozen["objectVersion"])
    data["releaseRevision"] = data.get("releaseRevision", 0) + 1
    row["releaseRevision"] = data["releaseRevision"]
    data["active"] = row["id"]
    row["expiresAt"] = time.time() + data["settings"]["trialDays"] * 86400
    record(
        row, "activate", "系统" if frozen["level"] in data["settings"]["auto"] else "操作人", reason, "active"
    )


def register(data, session, frozen, kind, reason=""):
    key = uid()
    frozen = dict(frozen, id=key, scope=data["scope"], revision=data["revision"])
    row = dict(id=key, at=now(), session=session, frozen=frozen, events=[], digest=digest(frozen))
    state = "pending" if kind == "proposals" else "insufficient" if reason else "blind"
    record(
        row,
        "create",
        frozen["author"],
        reason or ("等待人工评审" if state == "pending" else "等待独立盲评"),
        state,
    )
    data[kind].insert(0, row)
    return row


def proposal(data, session, body):
    target = body.get("target")
    require(target in ("code", "permission", "plugin", "schema", "evaluator", "experiment"), "请选择系统能力或评价方法")
    payload = {
        k: text(body, k, 40000 if k == "diff" else 2000)
        for k in ("author", "diff", "validation", "impact", "rollback")
    }
    changes_standard = re.search(
        r"评分|评估|评价|实验方法|阈值|裁决|门槛|rubric|evaluator|threshold|scor(e|ing)|benchmark",
        payload["diff"] + " " + payload["impact"],
        re.I,
    )
    level = 6 if target in ("evaluator", "experiment") or changes_standard else 5
    previous = body.get("previousId", "")
    if previous:
        old = item(data["proposals"], previous)
        verify(data, old, old["digest"])
        if old["state"] in ("approved", "pending"):
            record(old, "withdraw", payload["author"], "提案已修订，原审批作废", "withdrawn")
    return register(
        data, session, dict(payload, target=target, level=level, previousId=previous), "proposals"
    )


def review(data, session, body, action):
    row = item(data["proposals"], body.get("id"))
    verify(data, row, body.get("digest"))
    reviewer = text(body, "reviewer", 120)
    if action != "withdraw":
        independent(row, session, reviewer)
    require(
        row["state"] == "pending" or action == "withdraw" and row["state"] == "approved", "提案已处理", 409
    )
    state = {"approve": "approved", "reject": "rejected", "withdraw": "withdrawn"}[action]
    record(row, action, reviewer, text(body, "reason"), state)


def experiment(db, data, session, body, action):
    row = item(data["experiments"], body.get("id"))
    verify(data, row, body.get("digest"))
    if action == "grade":
        require(row["state"] == "blind", "本轮已裁决", 409)
        reviewer = text(body, "reviewer", 120)
        independent(row, session, reviewer)
        if row["frozen"].get("research"):
            candidate = item(data["research"], row["frozen"]["research"]["id"])
            require(candidate["session"] != session and canonical(candidate["author"]) != canonical(reviewer),
                    "作品研究提议人不能参与本次盲评", 403)
        state, reason, metrics = evaluate(row["frozen"], body.get("grades"))
        row["review"] = dict(
            reviewer=reviewer,
            evidence=text(body, "evidence"),
            metrics=metrics,
            grades=body["grades"],
            digest=row["digest"],
            state=state,
        )
        row["reviewDigest"] = digest(row["review"])
        if row["frozen"].get("admission"):
            row["regressions"] = rsi_monitor.regressions(metrics, row["frozen"]["admission"]["dimensions"])
        record(row, action, reviewer, reason, state)
        if (
            state == "passed"
            and eligible(row)
            and row["frozen"]["level"] in data["settings"]["auto"]
            and not data["active"]
            and row["frozen"]["revision"] == data["revision"]
            and not admission_block(db, data, row)
        ):
            activate(db, data, row, "独审通过，按事先授权限域试用")
    elif action == "activate":
        activate(db, data, row, text(body, "reason"))
    else:
        require(
            row["state"] == "active" or action == "rollback" and row["state"] == "paused",
            "试用状态已改变",
            409,
        )
        if row["id"] == data["active"]:
            data["active"] = ""
            data["releaseRevision"] = data.get("releaseRevision", 0) + 1
        record(row, action, "操作人", text(body, "reason"), "paused" if action == "pause" else "rolled_back")


FIELDS = {
    "configure": "settings expectedRevision",
    "feedback": "runId kind source note costFen classification quality",
    "research": "publicationId reportId observationId sourceDigest mode author note hypothesis",
    "revoke": "id reason",
    "freeze": "author hypothesis key classification samples baselineMinutes baselineFen steps expectedRevision researchId",
    "grade": "id digest reviewer evidence grades",
    "propose": "author target diff validation impact rollback previousId",
    **{a: "id digest reviewer reason" for a in ("approve", "reject", "withdraw")},
    **{a: "id digest reason" for a in ("activate", "pause", "rollback")},
}


def command(db, snapshot, data, session, body, app):
    action = text(body, "action")
    require(
        action in FIELDS
        and not body.keys()
        - set(FIELDS[action].split())
        - {"action", "version", "requestId", "bindingGeneration"},
        "操作参数无效，候选不得修改授权、模型或验收规则",
    )
    if "expectedRevision" in body:
        require(
            type(body["expectedRevision"]) is int and body["expectedRevision"] == data["revision"],
            "授权范围已更新，请刷新后核对",
            409,
        )
    if action == "configure":
        value = settings(body.get("settings"))
        if value != data["settings"]:
            data.update(settings=value, revision=data["revision"] + 1)
            reconcile(db, data)
    elif action == "research":
        require("bindingGeneration" in body, "请重新核对作品绑定")
        require(any(pin["kind"] in ("copy.text", "editorial.write") for pin in snapshot["nodes"].values()),
                "请选择可进行文案比较的工作流")
        rsi_publication.record(db, app, data, body, session)
    elif action == "feedback":
        feedback(db, data, body, app)
    elif action == "revoke":
        entry = item(data["feedback"], body.get("id"))
        require(not entry["revoked"], "反馈已撤销", 409)
        entry.update(revoked=True, revokeReason=text(body, "reason"), revokedAt=now())
    elif action == "freeze":
        require(
            any(pin["kind"] in ("copy.text", "editorial.write") for pin in snapshot["nodes"].values()),
            "该流程没有整理文案或采编写稿节点",
        )
        research = None
        if "researchId" in body:
            research = item(data.get("research", []), body["researchId"])
            issue = rsi_publication.issue(db, data["scope"], research)
            require(not issue, issue, 409)
            require(not research["synthetic"] or body.get("classification") == "synthetic",
                    "演练作品只能用于合成试验", 409)
        selected = list(recent(data).values())
        payload, reason = freeze(
            body, data["settings"], lambda key: measured_unit(db, data, key),
            selected,
        )
        if research:
            origin = research["source"]["origin"]
            require(not origin or all(u.get("runId") != origin["runId"] for u in payload["units"]
                                      if u["split"] == "holdout"), "研究来源不能再用作独立留出", 409)
            payload["research"] = rsi_publication.visible(research)
        if payload["classification"] == "measured":
            exposed = {
                h
                for r in data["experiments"]
                if r["frozen"]["classification"] == "measured"
                for unit in r["frozen"]["units"]
                for h in unit["identity"]
            }
            require(
                not any(
                    set(unit["identity"]) & exposed for unit in payload["units"] if unit["split"] == "holdout"
                ),
                "留出数据曾参与本版实验，请选择新的独立事件与材料",
                409,
            )
        # Descriptive denominator only. Only feedbackIds drive the method and continued admission.
        payload["baselineSnapshot"] = dict(summary(selected), ids=[r["id"] for r in selected])
        rsi_monitor.freeze_boundary(payload)
        payload["release"] = release_manifest(snapshot, data, payload)
        experiment_row = register(data, session, payload, "experiments", reason)
        if research:
            experiment_row["researchSession"] = research["session"]
    elif action == "propose":
        proposal(data, session, body)
    elif action in ("approve", "reject", "withdraw"):
        review(data, session, body, action)
    else:
        experiment(db, data, session, body, action)


def public(row, session):
    frozen = row["frozen"]
    result = {k: v for k, v in frozen.items() if k not in ("packets", "units")}
    result.update({k: v for k, v in row.items() if k not in ("frozen", "session", "review", "researchSession")})
    result.update(canReview=session not in (row["session"], row.get("researchSession")), version=frozen["scope"]["version"])
    if row["state"] == "blind" and result["canReview"]:
        result.update(key="", author="", hypothesis="", level=0, events=[])
        result.pop("release", None)
        result.pop("objectVersion", None)
        result.pop("admission", None)
        result.pop("feedbackIds", None)
        result.pop("baselineSnapshot", None)
        result.pop("research", None)
    if "packets" in frozen:
        result["pairs"] = (
            [{k: p[k] for k in ("id", "left", "right", "material")} for p in frozen["packets"]]
            if row["state"] == "blind"
            else []
        )
        result["metrics"] = row.get("review", {}).get("metrics")
        result["eligible"] = eligible(row)
        if "review" in row:
            result.update(review=row["review"], packets=frozen["packets"], units=frozen["units"])
    return result


def summary(rows):
    known = [r["costFen"] for r in rows if r["costFen"] is not None]
    return dict(
        windowDays=DAYS,
        count=len(rows),
        missingCosts=len(rows) - len(known),
        adopted=sum(r["kind"] == "adopt" for r in rows),
        costFen=sum(known) if known else None,
    )


def view(data, session):
    selected = recent(data)
    masked = {
        r["frozen"]["research"]["id"] for r in data["experiments"]
        if r["state"] == "blind" and r["frozen"].get("research")
        and session not in (r["session"], r.get("researchSession"))
    }
    return dict(
        data["scope"],
        active=data["active"],
        revision=data["revision"],
        feedback=list(audit_feedback(data, selected)),
        research=[rsi_publication.visible(c) for c in data.get("research", []) if c["id"] not in masked],
        settings=data["settings"],
        options=OPTIONS,
        baseline=summary(list(selected.values())),
        experiments=[public(r, session) for r in data["experiments"]],
        proposals=[public(r, session) for r in data["proposals"]],
    )


def read_trace(service, account, flow_id, version, experiment_id=None):
    """Read recorded decisions only. Inspecting a run never reconciles or changes a trial."""
    require(account and service.session, "请先选择经营账号", 403)
    generation = service.account(account)
    with running_writer(service.root), service.db() as db:
        snapshot = version_of(load(db, account, "flow", flow_id), version)
        data = ledger(db, account, generation, snapshot)
        history = []
        for row in data["experiments"]:
            if not any(e["action"] == "activate" for e in row["events"]):
                continue
            verify(data, row, row["digest"])
            events = [
                dict(action=e["action"], at=e["at"])
                for e in row["events"]
                if e["action"] in ("activate", "pause", "rollback", "stop")
            ]
            history.append(dict(id=row["id"], digest=row["digest"], events=events))
        if experiment_id is None:
            return dict(data["scope"], timeline=history)
        row = item(data["experiments"], experiment_id)
        verify(data, row, row["digest"])
        visible = public(row, service.session)
        references = visible.get("feedbackIds", [])
        if row["state"] == "passed":
            visible["admissionBlock"] = admission_block(db, data, row)
        if row.get("expiresAt"):
            visible["usage"] = rsi_monitor.trial_usage(db, data, row)
            references = [*references, *(r["feedbackId"] for r in visible["usage"]["rows"])]
        ids = set(references).union(visible.get("baselineSnapshot", {}).get("ids", []))
        selected = recent(data)
        replacements = {
            selected[f["runId"]]["id"]
            for f in data["feedback"]
            if f["id"] in ids and f["runId"] in selected
        }
        feedback = [
            f for f in audit_feedback(data, selected) if f["id"] in ids or f["id"] in replacements
        ]
        return dict(
            data["scope"],
            timeline=history,
            experiment=visible,
            options=OPTIONS,
            feedback=feedback,
        )


def request(service, account, flow_id, version=None, body=None, *, agent=False):
    require(account and service.session, "请先选择经营账号", 403)
    generation = service.account(account)
    with running_writer(service.root), service.db() as db:
        db.execute("BEGIN IMMEDIATE")
        flow = load(db, account, "flow", flow_id)
        if body is not None:
            bounded(body)
            version = body.get("version")
            require(
                type(body.get("bindingGeneration", generation)) is int
                and body.get("bindingGeneration", generation) == generation,
                "绑定已变化，请重新加载",
                409,
            )
            require(type(version) is int and version == flow["activeVersion"], "请核对当前已启用版本", 409)
        snapshot = version_of(flow, flow["activeVersion"] if version is None else version)
        data = ledger(db, account, generation, snapshot)
        reconcile(db, data)
        if body is not None:
            key = body.get("requestId")
            require(ident(key), "请提供唯一请求编号")
            receipt = digest(["rsi", key])
            signature = digest([data["scope"], body, service.session])
            prior = db.execute(
                "SELECT hash,result FROM commands WHERE account=? AND request=?", (account, receipt)
            ).fetchone()
            if prior:
                require(prior[0] == signature, "请求编号已用于其他操作", 409)
                if agent:
                    return json.loads(prior[1])
            else:
                require(
                    not agent or (body.get("action") in ("freeze", "propose") and "previousId" not in body
                                  and "researchId" not in body),
                    "委托仅可提议隔离候选",
                    403,
                )
                command(db, snapshot, data, service.session, body, service.app)
                if body["action"] in ("feedback", "revoke", "grade", "activate"):
                    reconcile(db, data)
                save(db, account, "rsi", data)
                result = {}
                if agent:
                    row = data["experiments" if body["action"] == "freeze" else "proposals"][0]
                    result = dict(candidateId=row["id"], state=row["state"], digest=row["digest"])
                db.execute(
                    "INSERT INTO commands VALUES(?,?,?,?)", (account, receipt, signature, json.dumps(result))
                )
                if agent:
                    return result
        result = view(data, service.session)
        for row, visible in zip(data["experiments"], result["experiments"]):
            if row["state"] == "passed":
                visible["admissionBlock"] = admission_block(db, data, row)
            elif row["state"] in ("paused", "rolled_back") and row.get("expiresAt"):
                # Display late receipts without mutating the stop-time snapshot.
                visible["usage"] = rsi_monitor.trial_usage(db, data, row)
        return result


def propose_node(ctx, inputs, config):
    payload = inputs.get("proposal")
    require(isinstance(payload, dict), "请提供隔离提案或实验参数")
    content = {k: inputs[k] for k in ("title", "body") if k in inputs}
    if ctx["trial"]:
        return dict(content, preview="正式运行时创建隔离候选，等待独立复核")
    ctx["guard"]()
    body = dict(
        payload,
        requestId=ctx["actionId"],
        version=ctx["version"],
        author="Agent",
        bindingGeneration=ctx["bindingGeneration"],
    )
    return content | request(
        FlowService(ctx["app"], session="agent"), ctx["accountId"], ctx["flowId"], body=body, agent=True
    )


def plugins():
    yield abstract_plugin()
    yield Plugin(
        kind="rsi.propose",
        label="持续改进 · 提出隔离候选",
        run=propose_node,
        preview=propose_node,
        inputs=["proposal"],
        outputs=["candidateId", "state", "digest"],
        effect="write",
        permissions=["rsi.propose"],
    )
