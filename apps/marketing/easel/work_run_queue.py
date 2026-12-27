"""Manual node scheduling inside WorkRuns' existing immediate transaction.

Only pending tickets compete. An awarded ticket uses the original attempt's
lease until dispatch, then the request is the sole holder even after timeout.
No model, worker, timer or platform action is started by this module.
"""

from datetime import datetime
import json
import os
import time

from fastapi import HTTPException

from . import work_run_plan as plan, work_runs_control as control
from .recovery_fence import require_dispatch


SCHEMA = [
    """CREATE TABLE IF NOT EXISTS work_run_queue(
        id TEXT PRIMARY KEY, run TEXT NOT NULL, node TEXT NOT NULL, revision INTEGER NOT NULL,
        generation INTEGER NOT NULL, epoch INTEGER NOT NULL, inputs TEXT NOT NULL,
        priority INTEGER NOT NULL, entered REAL NOT NULL, deadline TEXT NOT NULL,
        resource TEXT NOT NULL, scope TEXT NOT NULL, attempt TEXT UNIQUE REFERENCES work_run_attempt(id),
        taken REAL, closed TEXT, FOREIGN KEY(run,node) REFERENCES work_run_node(run,key))""",
    """CREATE TABLE IF NOT EXISTS work_queue_terms(
        ticket TEXT PRIMARY KEY REFERENCES work_run_queue, due REAL, quote INTEGER)""",
    """CREATE UNIQUE INDEX IF NOT EXISTS work_queue_open ON work_run_queue(run,node) WHERE closed IS NULL""",
    """CREATE INDEX IF NOT EXISTS work_queue_service ON work_run_queue(resource,taken)""",
    """CREATE INDEX IF NOT EXISTS work_queue_waiting ON work_run_queue(resource) WHERE closed IS NULL""",
]


def current(db, rid, key):
    return db.execute("SELECT * FROM work_run_queue WHERE run=? AND node=? AND closed IS NULL",
                      (rid, key)).fetchone()


def retire(store, db, rid, reason, key=None):
    rows = db.execute("""SELECT * FROM work_run_queue WHERE run=? AND closed IS NULL
                         AND attempt IS NULL AND (? IS NULL OR node=?)""", (rid, key, key)).fetchall()
    for row in rows:
        db.execute("UPDATE work_run_queue SET closed=? WHERE id=?", (reason, row["id"]))
        store.event(db, rid, row["node"], None, "dequeued", {"ticketId": row["id"], "reason": reason})


def check(store, db, run, node):
    if run["state"] != "active" or node["state"] != "pending":
        plan.conflict("仅可安排在制计划中的待领取节点")
    control.require_plan(db, run, node)
    reservation, _, manifest = store.admitted(db, run)
    plan.check_budget(db, run, run["budget"], reservation["cents"])
    store.require_dependencies(db, run["id"], node)
    if store.unresolved(db, run["id"], node["key"]):
        plan.conflict("原请求或费用未核清，请先核查")
    require_dispatch(store.directory.root)
    if node["kind"] == "copy":
        from .work_run_executor import model_authorization

        if store.release_pin(db, run["id"]):
            plan.conflict("限域试用正文请交接人工")
        if not model_authorization(store.directory.root, run["account"]).get("model"):
            plan.conflict("本号缺少有效模型授权，请配置后排队或交接人工")
        if manifest.get("manifestId") and not store.manifests.recover(
                run["account"], manifest["manifestId"], outbound=True)["ready"]:
            plan.conflict("正文素材未获出站授权，请核对清单或交接人工")
        store.model_admission(db, run)


def expire(store, db, node):
    """Only an unsent claim can be superseded without reconciling its request."""
    if node["state"] != "claimed":
        return node
    expired = db.execute("""UPDATE work_run_attempt SET state='expired' WHERE id=?
                            AND state='claimed' AND lease_until<=?
                            AND NOT EXISTS(SELECT 1 FROM work_run_request WHERE attempt=?)""",
                         (node["attempt"], time.time(), node["attempt"]))
    if not expired.rowcount:
        plan.conflict("当前节点已有有效租约或已提交请求，请先核查")
    db.execute("""UPDATE work_run_node SET attempt=NULL,actor=NULL,state='pending'
                  WHERE run=? AND key=?""", (node["run"], node["key"]))
    store.event(db, node["run"], node["key"], node["attempt"], "expired", {"generation": node["generation"]})
    return db.execute("SELECT * FROM work_run_node WHERE run=? AND key=?",
                      (node["run"], node["key"])).fetchone()


def command(store, db, run, node, data):
    rid, key = run["id"], node["key"]
    if data.get("expectedRevision") is None or data.get("expectedEpoch") is None:
        plan.conflict("请刷新并确认当前计划和暂停记录")
    ticket = current(db, rid, key)
    if data["action"] == "dequeue":
        if not ticket or ticket["id"] != data.get("ticketId"):
            plan.conflict("排队记录已变化，请刷新")
        retire(store, db, rid, "手动退出", key)
        return
    if ticket:
        plan.conflict("此节点已排队，请刷新后按原排队记录领取")
    if data.get("queueGeneration") != node["generation"]:
        plan.conflict("节点代次已变化，请刷新后重新排队")
    node = expire(store, db, node)
    check(store, db, run, node)
    work = store.owner(db, run["account"], run["work"])
    deadline = work["deadline"]
    if not deadline or datetime.fromisoformat(deadline).timestamp() <= time.time():
        plan.conflict("工作已过截止或缺少截止时间，请重新分配")
    terms = control.claim_terms(db, run, node)
    scope = (plan.baseline(db, run["work"]) or {}).get("campaign") or run["account"]
    priority = data.get("priority") or 0
    now = time.time()
    db.execute("""INSERT INTO work_run_queue(id,run,node,revision,generation,epoch,inputs,priority,
               entered,deadline,resource,scope) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
               (data["commandId"], rid, key, run["revision"], node["generation"], terms["controlEpoch"],
                terms["inputs"], priority, now, deadline, node["kind"], scope))
    due = datetime.fromisoformat(data["notBefore"]).timestamp() if data.get("notBefore") else None
    quote = data.get("quoteCents")
    if due is not None and due >= datetime.fromisoformat(deadline).timestamp():
        plan.conflict("可领取时刻必须早于工作截止")
    if due is not None or quote is not None:
        db.execute("INSERT INTO work_queue_terms VALUES(?,?,?)", (data["commandId"], due, quote))
    store.event(db, rid, key, None, "enqueued", {
        "notBefore": due, "quoteCents": quote,
        **terms, "ticketId": data["commandId"], "priority": priority, "entered": now,
        "deadline": deadline, "resource": node["kind"], "generation": node["generation"],
    })


def weights():
    """Optional trusted host configuration, campaign UUID (fallback account UUID) to share."""
    try:
        config = json.loads(os.environ.get("SUPERMARKETING_RUN_SCOPE_WEIGHTS", "{}"))
    except ValueError:
        return {}
    if not isinstance(config, dict):
        return {}
    return {k: v for k, v in config.items() if type(v) is int and 1 <= v <= 100}


def occupied(db, kind, now, exclude=None):
    """Account + production resource is the order key. A detached request still owns it."""
    return {row[0] for row in db.execute("""
        SELECT r.account FROM work_run_attempt a JOIN work_run r ON r.id=a.run
        JOIN work_run_node n ON n.run=a.run AND n.key=a.node
        LEFT JOIN work_run_request q ON q.attempt=a.id
        LEFT JOIN work_run_queue t ON t.attempt=a.id
        WHERE n.kind=? AND a.id IS NOT ? AND (
          q.state IN ('dispatching','running','stop_requested','unknown') OR
          (t.id IS NOT NULL AND n.attempt=a.id AND n.state='claimed' AND a.lease_until>?))""",
        (kind, exclude, now))}


def decisions(store, db, kind, account):
    """Return only this account's tickets. Never expose other work or blockers."""
    now = time.time()
    slot = plan.capacity(db, account, kind)
    busy = occupied(db, kind, now)
    shares = weights()
    served = dict(db.execute("""SELECT scope,COUNT(*) FROM work_run_queue
                                WHERE resource=? AND taken>? GROUP BY scope""", (kind, now - 3600)))
    ranked, result = [], {}
    for t in db.execute("""SELECT t.*,r.account,r.work,w.deadline AS actual,c.due,c.quote
                           FROM work_run_queue t JOIN work_run r ON r.id=t.run
                           JOIN allocation_work w ON w.id=r.work
                           LEFT JOIN work_queue_terms c ON c.ticket=t.id
                           WHERE t.resource=? AND t.closed IS NULL ORDER BY t.rowid""", (kind,)):
        ready = max(t["entered"], t["due"] or 0)
        age = max(0, int((now - ready) // 300))
        seconds = datetime.fromisoformat(t["deadline"]).timestamp() - now
        urgent = 0 < seconds <= 900
        share = shares.get(t["scope"], 1)
        recent = served.get(t["scope"], 0)
        # A bounded deadline boost and service penalty cannot defeat unbounded aging.
        score = t["priority"] + age + (2 if urgent else 0) - min(8, recent / share)
        item = dict(ticketId=t["id"], priority=t["priority"], entered=t["entered"], deadline=t["deadline"],
                    aging=age, urgent=urgent, weight=share, recent=recent, score=score,
                    used=slot["used"], limit=slot["limit"], wait="")
        if t["due"] is not None:
            item["notBefore"] = t["due"]
        if t["quote"] is not None:
            item["quoteCents"] = t["quote"]
        if t["account"] == account:
            result[(t["run"], t["node"])] = item
        if seconds <= 0 or t["actual"] != t["deadline"]:
            item["wait"] = "截止已过或有变更，请退出队列并重新分配"
            continue
        if ready > now:
            item["wait"] = "未到预约领取时刻，到时请刷新队列"
            continue
        if t["account"] in busy:
            item["wait"] = "本号同类步骤已占用，请核对领取记录或原请求，再刷新"
            continue
        run = store.run(db, t["account"], t["work"], t["run"])
        node = db.execute("SELECT * FROM work_run_node WHERE run=? AND key=?", (t["run"], t["node"])).fetchone()
        try:
            check(store, db, run, node)
            if t["quote"] is not None:
                costs = plan.fees(db, run["work"])
                available = run["budget"] - costs["actual"] - costs["reserved"]
                if costs["unbounded"]:
                    plan.conflict("原请求费用未明，请先核账再核对报价")
                if t["quote"] > available:
                    plan.conflict(f"报价 {t['quote']} 分超过可用预算 {available} 分，请退队调整报价或修订预算")
            terms = control.claim_terms(db, run, node)
            if (t["revision"] != run["revision"] or t["epoch"] != terms["controlEpoch"]
                    or t["generation"] != node["generation"] or t["inputs"] != terms["inputs"]):
                plan.conflict("计划或依赖已变化，请退出队列并重新确认")
        except HTTPException as exc:
            item["wait"] = str(exc.detail)
            continue
        except (OSError, ValueError, KeyError, TypeError):
            item["wait"] = "原计划或材料暂不可读，请核对后刷新"
            continue
        ranked.append(((-score, seconds, ready), t, item))
    heads = {}
    for _, ticket, item in sorted(ranked, key=lambda row: row[0]):
        owner = ticket["account"]
        if owner in heads:
            first = heads[owner]
            item["wait"] = "请先处理本号排在前面的同类节点"
            if owner == account:
                item["ahead"] = first["node"]
                item["href"] = plan.resume_href(db, first["work"], first["run"])
            continue
        heads[owner] = ticket
        item["rank"] = len(heads)
        if slot["wait"]:
            item["wait"] = slot["wait"]
        elif slot["limit"] is not None and slot["used"] + len(heads) > slot["limit"]:
            item["wait"] = "本轮名额优先分给排在前面的账号，请稍后刷新"
    return result


def claim(store, db, run, node, data):
    ticket = current(db, run["id"], node["key"])
    if not ticket:
        if data.get("ticketId"):
            plan.conflict("此排队记录已结束，请刷新核对原领取结果")
        return None
    if ticket["id"] != data.get("ticketId"):
        plan.conflict("请按当前排队记录领取，刷新后重试")
    if ticket["resource"] != node["kind"]:
        plan.conflict("步骤类型已变化，请重新排队")
    item = decisions(store, db, node["kind"], run["account"])[(run["id"], node["key"])]
    if item["wait"]:
        plan.conflict(item["wait"])
    return item


def require_order(db, account, kind, attempt):
    if account in occupied(db, kind, time.time(), attempt):
        plan.conflict("本号同类步骤已占用，请核查原领取或原请求")


def describe(store, db, run, nodes):
    """Return the original claim identity even after the queue record closes."""
    rankings = {}
    for node in nodes:
        aid = node["attemptId"]
        if aid and node["state"] == "claimed":
            attempt = db.execute("SELECT request FROM work_run_attempt WHERE id=?", (aid,)).fetchone()
            terms = control.event(db, aid, "claimed")
            if attempt and terms.get("queue"):
                node["reserved"] = {**terms["queue"], "requestId": attempt["request"]}
                slot = plan.capacity(db, run["account"], node["kind"], current=attempt["request"])
                node["reserved"]["wait"] = slot["wait"]
        if node["state"] != "pending" or not current(db, run["id"], node["key"]):
            continue
        kind = node["kind"]
        if kind not in rankings:
            rankings[kind] = decisions(store, db, kind, run["account"])
        node["ticket"] = rankings[kind].get((run["id"], node["key"]))
