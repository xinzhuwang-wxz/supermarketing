"""Admission and settlement rules over the existing work ledger.

Pending nodes are plan intents. A leased attempt gets one request, whose
execute_requested event pins the immutable handoff. The executor inbox owns
delivery deduplication. No request payload or provider secrets are journaled.
"""

from hashlib import sha256
import json
import time

from . import work_run_plan as plan


TERMINAL = {"completed", "failed", "stopped"}


def fingerprint(db, run, node):
    """Exclude unrelated plan edits, include the actual transitive input identities."""
    graph = plan.graph(db, run["id"])
    seen = {}
    pending = [node["key"]]
    for key in pending:
        if key in seen:
            continue
        item = graph.get(key)
        if item is None:
            plan.conflict("执行依赖已丢失")
        seen[key] = [item["kind"], item["label"], item["dependsOn"]]
        if key != node["key"]:
            seen[key].extend([item["artifactId"], item["generation"]])
        pending.extend(item["dependsOn"])
    basis = [run["id"], run["account"], run["work"], run["compile"], run["reservation"],
             plan.effective_manifest(db, run), run["branch"], run["package"], run["method"], seen]
    spec = plan.settings(db, run["id"]).get(node["key"], {}).get("cover")
    if spec:
        basis.append(spec)
    return sha256(json.dumps(basis, sort_keys=True).encode()).hexdigest()


def require_plan(db, run, node):
    """The current claim must still be in the admitted revision, not just in the node table."""
    marker = db.execute("""SELECT 1 FROM work_run_event WHERE run=? AND kind='admitted'""", (run["id"],)).fetchone()
    if not marker:
        if db.execute("SELECT 1 FROM work_run_plan WHERE run=? UNION ALL SELECT 1 FROM work_generation_contract WHERE run=?",
                      (run["id"], run["id"])).fetchone():
            plan.conflict("原运行准入记录缺失")
        return  # Unversioned legacy records have no revision snapshot to check.
    revision = db.execute("""SELECT budget FROM work_run_plan WHERE run=? AND revision=?""",
                          (run["id"], run["revision"])).fetchone()
    if not revision or revision["budget"] != run["budget"]:
        plan.conflict("当前计划修订或预算凭据不完整")
    saved = db.execute("""SELECT detail FROM work_run_event WHERE run=? AND kind IN ('admitted','plan_revised')
                          ORDER BY id DESC LIMIT 1""", (run["id"],)).fetchone()
    prior = json.loads(saved["detail"])
    if "graph" in prior:
        snapshot = prior["graph"].get(node["key"])
        if (prior.get("revision") != run["revision"] or not snapshot or snapshot["kind"] != node["kind"]
                or snapshot["label"] != node["label"] or snapshot["dependsOn"] != json.loads(node["dependencies"])):
            plan.conflict("当前节点与已准入的计划不符，请核查原修订")


def claim_terms(db, run, node):
    return {"revision": run["revision"], "controlEpoch": plan.control(db, run["id"])["epoch"],
            "inputs": fingerprint(db, run, node)}


def event(db, attempt_id, kind="execute_requested"):
    row = db.execute("SELECT detail FROM work_run_event WHERE attempt=? AND kind=? ORDER BY id LIMIT 1",
                     (attempt_id, kind)).fetchone()
    return json.loads(row[0]) if row else {}


def obsolete(db, run, node, terms):
    if run["state"] in ("paused", "superseded"):
        return True
    if terms.get("controlEpoch", 0) != plan.control(db, run["id"])["epoch"]:
        return True
    if terms.get("inputs") and terms["inputs"] != fingerprint(db, run, node):
        return True
    return False


def require_claim(db, run, node, attempt):
    require_plan(db, run, node)
    terms = event(db, attempt["id"], "claimed")
    if (not terms or terms.get("requestId") != attempt["request"] or terms.get("generation") != attempt["generation"]
            or node["state"] != "claimed" or node["attempt"] != attempt["id"]
            or node["generation"] != attempt["generation"] or attempt["state"] != "claimed"
            or attempt["lease_until"] <= time.time() or obsolete(db, run, node, terms)):
        plan.conflict("没有该节点有效领取，原请求不可重发")


def handoff(db, run, node, attempt, stage, limit, command_id, model):
    return {**claim_terms(db, run, node), "cover": plan.settings(db, run["id"]).get(node["key"], {}).get("cover"),
            "commandId": command_id,
            "requestId": attempt["request"], "generation": attempt["generation"],
            "stageManifestId": stage, "modelFeeLimit": limit, "model": model,
            "budgetCents": run["budget"], "mode": attempt["mode"], "fault": attempt["fault"]}


def context(db, run, node, attempt, action):
    """Materialize only persisted identities, never values supplied by a retry."""
    terms = event(db, attempt["id"])
    possible = bool(event(db, attempt["id"], "dispatch_authorized"))
    return {
        "accountId": run["account"], "workId": run["work"], "runId": run["id"],
        "node": node["key"], "nodeKind": node["kind"], "attemptId": attempt["id"],
        "generation": attempt["generation"], "requestId": attempt["request"],
        "compileId": run["compile"], "manifestId": run["manifest"], "branch": run["branch"],
        "packageVersion": run["package"], "mode": attempt["mode"], "fault": attempt["fault"],
        "modelFeeLimit": terms.get("modelFeeLimit"), "stageManifestId": terms.get("stageManifestId"),
        "planRevision": terms.get("revision"), "controlEpoch": terms.get("controlEpoch", 0),
        "cover": terms.get("cover"), "effectPossible": possible, "action": action,
    }


def replay(db, run, data):
    """After a lost response, only the original explicit execution command may redeliver."""
    if data["action"] != "execute":
        return None
    attempt = db.execute("""SELECT a.*,q.state AS delivery FROM work_run_attempt a JOIN work_run_request q
                          ON q.attempt=a.id AND q.id=a.request
                          WHERE a.run=? AND a.node=? AND a.generation=? AND q.state IN ('dispatching','running','unknown','stop_requested')""",
                         (run["id"], data.get("node"), data.get("generation"))).fetchone()
    if not attempt:
        return None
    terms = event(db, attempt["id"])
    if terms.get("commandId") != data["commandId"]:
        return None
    node = db.execute("SELECT * FROM work_run_node WHERE run=? AND key=?", (run["id"], attempt["node"])).fetchone()
    if not node:
        return None
    ctx = context(db, run, node, attempt, "execute")
    if (attempt["delivery"] != "dispatching" or ctx["effectPossible"] or node["state"] != "running" or node["attempt"] != attempt["id"]
            or attempt["lease_until"] <= time.time() or obsolete(db, run, node, terms)):
        ctx["action"] = "reconcile"
    return ctx


def require_intent(db, run, node, ctx):
    require_plan(db, run, node)
    terms = event(db, ctx["attemptId"])
    if (not terms or terms.get("cover") != ctx.get("cover") or obsolete(db, run, node, terms) or terms.get("revision") != ctx["planRevision"]
            or terms.get("stageManifestId") != ctx.get("stageManifestId")
            or terms.get("requestId") != ctx["requestId"] or terms.get("generation") != int(ctx["generation"])
            or terms.get("mode") != ctx["mode"] or terms.get("fault") != ctx["fault"]
            or ctx["nodeKind"] != node["kind"] or ctx["manifestId"] != run["manifest"]
            or ctx["compileId"] != run["compile"]):
        plan.conflict("执行意图、输入或准入代次已变化，请核对原请求")
    return terms


def receipt_terms(attempt, receipt, *, possible):
    """An ambiguous observation cannot turn a paid obligation into a free result."""
    state = receipt.get("state")
    ended = receipt.get("processTreeEnded") is True
    if not isinstance(state, str) or state not in TERMINAL | {"running", "unknown", "stop_requested"} or (state == "stopped" and not ended):
        state = "unknown"
    fee = receipt.get("feeStatus", "unknown")
    amount = receipt.get("feeCents")
    if not isinstance(fee, str):
        return state, ended, "unknown", None
    if amount is not None and (type(amount) is not int or not 0 <= amount <= 10**12):
        return state, ended, "unknown", None
    if attempt["mode"] == "local" and state == "completed" and not ended:
        return "unknown", ended, "unknown", None
    if attempt["mode"] == "dsh":
        if state not in TERMINAL:
            return state, ended, "unknown" if state == "unknown" else "pending", None
        if fee == "not_submitted" and state in ("stopped", "failed") and not possible and not receipt.get("submitted"):
            return state, ended, fee, None
        if fee == "unreported" and amount is None:
            return state, ended, fee, None
        # Invoices can only be committed by record_fee with their unique bill line.
        return state, ended, "unknown", None
    if fee not in {"local", "simulated", "not_submitted", "pending", "unknown"} or amount not in (None, 0):
        return state, ended, "unknown", None
    return state, ended, fee, amount


def late(db, run, node, attempt):
    return (node["attempt"] != attempt["id"] or node["generation"] != attempt["generation"]
            or attempt["lease_until"] <= time.time() or obsolete(db, run, node, event(db, attempt["id"])))
