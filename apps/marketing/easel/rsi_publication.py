"""Work observations are research prompts, never trial feedback or measured samples."""

import json

from fastapi import HTTPException

from .feedback_learning import signals
from .feedback_observations import Feedback, checksum, now
from .manuscripts import Manuscripts, Missing
from .rsi_evaluation import text
from .skills_flow.graph import digest, require
from .skills_flow.service import uid, version_of


def publication_run(db, app, pub):
    """Trust neither a pasted link nor draft metadata without the actual creation receipt."""
    if not pub.get("manuscriptId"):
        return None
    try:
        draft = Manuscripts(app.OUTPUTS_DIR).get(pub["manuscriptId"])
    except (Missing, OSError):
        return None
    meta = draft.get("metadata", {})
    if not meta.get("runId") or not any(
        v["id"] == pub["manuscriptVariantId"] and v.get("accountId") == pub["accountId"]
        for v in draft["variants"]
    ):
        return None
    raw = db.execute(
        "SELECT body FROM objects WHERE account=? AND kind='run' AND id=?", (pub["accountId"], meta["runId"])
    ).fetchone()
    if not raw:
        return None
    run = json.loads(raw[0])
    if (
        run["trial"] or run["status"] != "completed" or run["id"] != meta["runId"]
        or run["flowId"] != meta.get("flowId")
        or any(run[k] != pub[k] or meta.get(k) != pub[k] for k in ("accountId", "bindingGeneration"))
    ):
        return None
    for step in run["steps"]:
        if step["flowId"] != run["flowId"] or step["status"] != "completed":
            continue
        if run["snapshot"]["nodes"][step["nodeId"]]["kind"] not in ("manuscript.draft", "editorial.deliver"):
            continue
        output = step["output"]
        for receipt in output.get("receipts", [output]):
            if (
                receipt.get("manuscriptId") == pub["manuscriptId"]
                and receipt.get("variantId") == pub["manuscriptVariantId"] and not receipt.get("reused")
            ):
                flow_digest = run["snapshot"]["digest"]
                policy = run.get("policies", {}).get(flow_digest, {})
                return dict(
                    runId=run["id"], flowId=run["flowId"], version=run["version"], flowDigest=flow_digest,
                    method=policy.get("key"), trialId=policy.get("id"), methodDigest=policy.get("digest"),
                    synthetic=any(p.get("classification") == "synthetic" for p in run.get("policies", {}).values())
                    or simulated_feedback(db, pub, run),
                )
    return None


def simulated_feedback(db, pub, run):
    scope = dict(accountId=pub["accountId"], bindingGeneration=pub["bindingGeneration"],
                 flowId=run["flowId"], version=run["version"], flowDigest=run["snapshot"]["digest"])
    row = db.execute("SELECT body FROM objects WHERE account=? AND kind='rsi' AND id=?",
                     (pub["accountId"], digest(scope))).fetchone()
    return bool(row and any(
        f["runId"] == run["id"] and f["classification"] == "synthetic"
        for f in json.loads(row[0])["feedback"]
    ))


def evidence(db, account, generation, ref):
    pid = text(ref, "publicationId", 64)
    rid = text(ref, "reportId", 64)
    oid = text(ref, "observationId", 64)
    with signals(db) as ledger:
        report, basis = Feedback.current_work_report(ledger, account, rid, pid, generation)
        pub = Feedback.publication(ledger, account, pid)
        manifest = report["inputManifest"]
        require(any(
            i["publicationId"] == pid and i["observationId"] == oid and i["publicationSha256"] == checksum(pub)
            for i in manifest["inputs"]
        ), "所选观察与作品或报告不一致", 409)
        item = json.loads(ledger.execute(
            "SELECT body FROM feedback_observation WHERE account=? AND id=?", (account, oid)
        ).fetchone()[0])
        require(item["publicationId"] == pid and item["value"] is not None and item["evidence"].strip(),
                "缺少本作品的观察值或依据，请先补齐", 409)
        definition = manifest["definition"]
        require(definition["aggregation"] != "pooled_percent" or item.get("denominatorValue"),
                "比率的曝光分母缺失或为零，请补齐后再研究", 409)
        fields = ("publicationId", "actualTitle", "workLink", "workId", "versionId", "operationId",
                  "manuscriptId", "manuscriptVariantId", "manuscriptRevision", "reviewedRevision")
        result = {k: pub[k] for k in fields if pub.get(k)}
        result.update({k: item.get(k) for k in (
            "eventId", "observationId", "source", "evidence", "windowStart", "windowEnd", "observedAt",
            "value", "metric", "denominatorValue", "revision", "supersedes",
        )})
        result.update(
            name=definition["name"], unit=definition["unit"], reportId=rid, reportVersion=report["version"],
            publicationSource=pub["source"], basis=basis, manifestDigest=report["inputManifestSha256"],
        )
        return result, pub


def resolve(db, app, account, generation, ref):
    result, pub = evidence(db, account, generation, ref)
    result["origin"] = publication_run(db, app, pub)
    return dict(result, digest=digest(result))


def preview(service, account, generation, ref):
    require(account and service.session and generation == service.account(account), "账号绑定已变化", 409)
    with service.db() as db:
        result = resolve(db, service.app, account, generation, ref)
        flows = []
        for (raw,) in db.execute("SELECT body FROM objects WHERE account=? AND kind='flow'", (account,)):
            flow = json.loads(raw)
            if not flow["activeVersion"]:
                continue
            snapshot = version_of(flow, flow["activeVersion"])
            if any(pin["kind"] in ("copy.text", "editorial.write") for pin in snapshot["nodes"].values()):
                flows.append(dict(id=flow["id"], name=flow["name"], version=flow["activeVersion"]))
        return dict(source=result, flows=flows)


def record(db, app, data, body, session):
    scope = data["scope"]
    source = resolve(db, app, scope["accountId"], scope["bindingGeneration"], body)
    require(source["digest"] == body.get("sourceDigest"), "来源已变化，请重新核对", 409)
    origin = source["origin"]
    linked = origin and all(origin[k] == scope[k] for k in ("flowId", "version", "flowDigest"))
    require(body.get("mode") == ("linked" if linked else "study"), "请明确核对原运行或另建研究", 409)
    candidates = data.setdefault("research", [])
    fields = dict(author=text(body, "author", 120), note=text(body, "note"), hypothesis=text(body, "hypothesis"))
    for candidate in candidates:
        old = candidate["source"]
        if old["reportId"] == source["reportId"] and old["observationId"] == source["observationId"]:
            require(all(candidate[k] == v for k, v in fields.items()) and source == old,
                    "本版观察已有研究，请回试验与盲评查看原记录", 409)
            return
    candidates.insert(0, dict(
        **fields, id=uid(), at=now(), source=source, mode=body["mode"], session=session,
        synthetic=source["basis"] == "simulation" or bool(origin and origin["synthetic"]),
    ))


def issue(db, scope, candidate):
    source = candidate["source"]
    try:
        latest, _ = evidence(db, scope["accountId"], scope["bindingGeneration"], source)
    except HTTPException as exc:
        return str(exc.detail)
    if any(source[k] != v for k, v in latest.items()):
        return "原作品依据已变化，请按最新报告重新研究"
    origin = source.get("origin")
    if origin and not candidate["synthetic"]:
        run = dict(id=origin["runId"], flowId=origin["flowId"], version=origin["version"],
                   snapshot=dict(digest=origin["flowDigest"]))
        if simulated_feedback(db, scope, run):
            return "原运行已标记为演练，请重新核对研究依据"
    return ""


def visible(candidate):
    return {k: v for k, v in candidate.items() if k != "session"}
