"""Bounded, read-only business trace for a task already visible to the current operator."""

from hashlib import sha256
import json
import re

from fastapi import APIRouter, HTTPException, Query, Request, Response

from easel import operations_inbox as inbox
from easel.operating_model import RECORDS, connections, digest
from web.business_access import checked_scope, generation, resolve_task

EVENTS = {
    "dispatch_authorized": "放行原请求", "admitted": "固定执行基线", "plan_revised": "修订计划", "claimed": "领取步骤", "paused": "暂停派发",
    "resumed": "恢复运行", "superseded": "后续运行接替", "execute_requested": "提交执行请求",
    "stop_requested": "申请停止", "reconcile_requested": "核查原请求", "receipt": "收到执行回执",
    "late_evidence": "迟到结果留证", "adoption_rejected": "采用检查未通过", "candidate_saved": "保留候选",
    "adopted": "采用产物", "human_adopted": "人工提交产物", "handoff": "转交人工",
    "retry": "局部重试", "fee_recorded": "核对账单", "fee_reconciled": "查回费用",
    "withdrawn_before_dispatch": "派发前撤回", "release_pinned": "固定试用版本",
}
STEPS = {"completed": "完成", "running": "执行中", "failed": "失败", "waiting": "等待确认",
         "interrupted": "中断", "cancelled": "已取消"}
TOOLS = {"trigger": "触发", "copy.text": "处理文本", "manuscript.draft": "建立草稿",
         "human": "人工决定", "subflow": "子流程", "dataset": "读取资料", "editorial.collect": "采集来源",
         "editorial.compose": "撰写正文", "editorial.review": "独立审校"}
LIMIT = 24
LIMITS = {"events": LIMIT, "links": 12, "plan": 8}


class TraceWindow:
    """Fingerprint the ordered source records while retaining just one page per branch."""

    def __init__(self, branch, cursor):
        self.branch = branch
        self.offset = 0
        if branch or cursor:
            match = re.fullmatch(r"[a-f0-9]{64}\.([1-9][0-9]{0,8})", cursor)
            if branch not in LIMITS or not match:
                raise HTTPException(409, "追踪页已失效，请重新读取")
            self.offset = int(match[1])
        self.counts = dict.fromkeys(LIMITS, 0)
        self.rows = {key: [] for key in LIMITS}
        self.source = sha256()

    def add(self, key, identity, value):
        index = self.counts[key]
        self.counts[key] += 1
        self.source.update(digest([key, identity, value]).encode())
        start = self.offset if key == self.branch else 0
        if start <= index < start + LIMITS[key]:
            self.rows[key].append(value)

    def finish(self, result, item, cursor):
        # No persistent cursor store. Resolve access on every request, then compare
        # full identities (including off-page records), never shortened display IDs.
        baseline = digest([result, item, self.source.hexdigest()])

        def token(key, index):
            return f"{digest([baseline, key, LIMITS[key], index])}.{index}" if index else ""

        if cursor and (cursor != token(self.branch, self.offset)
                       or self.offset >= self.counts[self.branch] or self.offset % LIMITS[self.branch]):
            raise HTTPException(412, "追踪记录已变化，请重新读取")
        result.update(self.rows, pages={}, branch=self.branch, cursor=cursor)
        for key, limit in LIMITS.items():
            start = self.offset if key == self.branch else 0
            total = self.counts[key]
            result["pages"][key] = dict(
                offset=start, total=total,
                previous=token(key, start - limit) if start > limit else "",
                next=token(key, start + limit) if start + limit < total else "",
            )
        result["hasEarlier"] = bool(result["pages"]["events"]["next"])


def ref(value):
    return value[:10] if isinstance(value, str) and re.fullmatch(r"[0-9a-f-]{24,64}", value) else ""


def link(target):
    return target if target and re.fullmatch(r"#/[a-zA-Z0-9_./-]{1,500}", target) and ".." not in target else None


def run_details(root, account, current, item, result, window):
    with inbox.ledger(root / "signals.sqlite3", "work_run") as db:
        run = db and db.execute("""SELECT r.* FROM work_run r JOIN allocation_work w ON w.id=r.work
                                WHERE r.id=? AND r.account=? AND w.account=r.account AND r.work=?""",
                                (item["id"], account, item["context"]["工作"])).fetchone()
        if not run or str(run["revision"]) != item["revision"]:
            raise HTTPException(409, "执行计划已变化，请刷新任务")
        if "work_generation_contract" in inbox.tables(db):
            binding = db.execute("SELECT json_extract(snapshot,'$.bindingGeneration') FROM work_generation_contract WHERE run=?",
                                 (run["id"],)).fetchone()
            if binding and binding[0] != current:
                raise HTTPException(403, "原运行的授权代次已变化")
        window.source.update(digest(dict(run)).encode())
        result["facts"].extend([["账号包", f"v{run['package']}"], ["方法", f"v{run['method']}"],
                                ["素材", f"{ref(run['asset'])} · v{run['asset_version']}"],
                                ["上下文清单", ref(run["manifest"])], ["预算", f"{run['budget']} 分"]])
        for p in db.execute("""SELECT revision,budget,json_array_length(added),json_array_length(affected),added,affected,evidence
                            FROM work_run_plan WHERE run=? ORDER BY revision DESC""", (run["id"],)):
            window.add("plan", tuple(p), f"计划 v{p[0]} · 新增 {p[2]} 步 · 影响 {p[3]} 步 · 预算 {p[1]} 分")
        for e in db.execute("""SELECT e.id,e.node,e.attempt,e.created,e.kind,n.kind AS tool,a.generation,a.request,
                            json_extract(e.detail,'$.stageManifestId') AS stage,
                            json_extract(e.detail,'$.artifactId') AS artifact
                            FROM work_run_event e LEFT JOIN work_run_node n ON n.run=e.run AND n.key=e.node
                            LEFT JOIN work_run_attempt a ON a.id=e.attempt AND a.run=e.run
                            WHERE e.run=? ORDER BY e.id DESC""", (run["id"],)):
            label = {"cover": "图像", "copy": "文本"}.get(e["tool"])
            parts = [label, EVENTS.get(e["kind"], "运行记录"), f"第 {e['generation']} 代" if e["generation"] else None]
            references = [f"{title} {ref(e[k])}" for title, k in (("请求", "request"), ("清单", "stage"), ("产物", "artifact"))
                          if ref(e[k])]
            window.add("events", tuple(e), [e["created"], " · ".join(filter(None, parts + references))])


def flow_details(root, account, current, item, result, window):
    with inbox.ledger(root / "skills-flow.sqlite3", "objects") as db:
        row = db and db.execute("""SELECT body,updated FROM objects WHERE account=? AND kind='run' AND id=?""",
                                (account, item["id"])).fetchone()
        if not row:
            raise HTTPException(409, "原流程运行已变化")
        run = json.loads(row[0])
        window.source.update(sha256(row[0].encode()).digest())
    version = "" if run["trial"] else str(run["version"])
    if (inbox.when(row["updated"]) != item["at"] or run["id"] != item["id"]
            or run["accountId"] != account or version != item["revision"]
            or run["flowId"] != item["reference"] or run.get("bindingGeneration") != current):
        raise HTTPException(409, "原流程或绑定已变化")
    snapshot = run.get("snapshot", {})
    if ref(snapshot.get("digest")):
        result["facts"].append(["流程快照", ref(snapshot["digest"])])
    if ref(run.get("draftContractDigest")):
        result["facts"].append(["交稿要求", ref(run["draftContractDigest"])])
    if snapshot:
        window.add("plan", snapshot.get("digest"), f"固定 {len(snapshot.get('nodes', {}))} 个节点 · {len(snapshot.get('datasets', {}))} 份数据集")
    for step in reversed(run["steps"]):
        pin = snapshot.get("nodes", {}).get(step.get("nodeId"), {}) if step.get("flowId") == run["flowId"] else {}
        tool = TOOLS.get(pin.get("kind"), {"write": "写入", "read": "读取"}.get(step.get("effect"), "流程步骤"))
        action = ref(step.get("actionId"))
        window.add("events", step.get("nodeId"), [inbox.when(step.get("startedAt")), " · ".join(filter(None, (
            tool, STEPS.get(step.get("status"), "已登记"), f"第 {step['attempt']} 次" if type(step.get("attempt")) is int else "",
            "操作 " + action if action else "")))])


def routes(web):
    router = APIRouter(tags=["operations"])

    @router.get("/api/operations-inbox/trace")
    def trace(request: Request, response: Response, accountId: str = Query(max_length=64),
              kind: str = Query(max_length=32), taskId: str = Query(max_length=640),
              revision: str = Query(max_length=256), bindingGeneration: int | None = Query(None, ge=0),
              changeId: str = Query("", max_length=64), branch: str = Query("", max_length=16),
              cursor: str = Query("", max_length=80)):
        scope = checked_scope(web, request, accountId, bindingGeneration)
        snapshot, item = resolve_task(web, scope, kind, taskId, revision=revision, marker=changeId)
        window = TraceWindow(branch, cursor)
        result = dict(accountId=accountId, bindingGeneration=bindingGeneration, kind=kind, id=taskId,
                      revision=revision, status=item["status"], at=item["at"], target=link(item["target"]),
                      facts=[], changeId=digest(item))
        for name in ("工作", "活动", "机会", "分配", "流程", "运行", "作品版本"):
            value = ref(item["context"].get(name))
            if value and value != ref(taskId):
                result["facts"].append([name, value])
        for relation, other in connections(scope, snapshot, item):
            target = link(other["target"])
            if target:
                window.add("links", other, dict(kind=other["kind"], status=other["status"], target=target,
                                            title=other["title"][:180], relation=relation, at=other["at"],
                                            domain=RECORDS[other["kind"]].owner.value,
                                            revision=other["revision"], id=ref(other["id"])))
        try:
            if kind == "run":
                run_details(web.OPERATING_ACCOUNTS.root, accountId, bindingGeneration, item, result, window)
            elif kind == "flow":
                flow_details(web.OPERATING_ACCOUNTS.root, accountId, bindingGeneration, item, result, window)
            elif kind == "schedule":
                for receipt in reversed(item.get("deliveries", [])):
                    window.add("events", receipt, [receipt.get("deliveredAt") or receipt.get("scheduledAt"),
                                             "已投递到会话" if receipt.get("deliveredAt") else "未取得投递回执"])
            elif kind == "manuscript":
                for check, label in item.get("checks", {}).items():
                    window.add("plan", check, label)
                if item["at"]:
                    window.add("events", revision, [item["at"], f"保存稿件 v{revision}"])
        except HTTPException:
            raise
        except inbox.READ_ERRORS:
            raise HTTPException(409, "原记录不完整，请回到任务核对") from None
        window.finish(result, item, cursor)
        if generation(web, request, accountId) != bindingGeneration:
            raise HTTPException(409, "读取期间绑定已变化")
        response.headers["Cache-Control"] = "private, no-store"
        return result

    return router
