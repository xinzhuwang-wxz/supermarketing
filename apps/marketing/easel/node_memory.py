"""Account-local experience and decisions. Manifests store references, never the prose."""

from datetime import datetime
from hashlib import sha256
import json
import re
import time
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import asset_knowledge, sku_library as sku

KINDS = {
    "fact": "确认事实",
    "episode": "情景经验",
    "preference": "偏好规则",
    "method": "方法参考",
    "counterexample": "限时反例",
}
STATES = {
    "candidate": "待确认",
    "active": "已生效",
    "suspended": "已隔离",
    "withdrawn": "已撤回",
    "replaced": "已替代",
    "forgotten": "已遗忘",
}
Stage = Literal["all", "routing", "research", "production", "review", "evaluation"]


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    commandId: UUID
    bindingGeneration: int = Field(ge=0)
    kind: Literal["fact", "episode", "preference", "method", "counterexample"]
    subject: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=4000)
    source: str = Field(min_length=1, max_length=240)
    evidence: str = Field(min_length=1, max_length=600)
    counterexample: str = Field(default="", max_length=600)
    conditions: str = Field(default="", max_length=400)
    exceptions: str = Field(default="", max_length=400)
    flowId: str = Field(default="", pattern=r"^(?:[0-9a-f]{32})?$")
    workId: str = Field(default="", max_length=180)
    branch: str = Field(default="", max_length=180)
    purpose: Stage = "all"
    start: datetime
    end: datetime
    assetId: UUID | None = None
    fragment: int | None = Field(default=None, ge=1)
    supersedes: UUID | None = None


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    commandId: UUID
    bindingGeneration: int = Field(ge=0)
    revision: int = Field(ge=1)
    action: Literal["activate", "suspend", "challenge", "withdraw", "forget"]
    reason: str = Field(min_length=1, max_length=300)


def generation(db, account):
    return sku.row(db, "SELECT generation FROM directory.account WHERE id=?", (account,), "经营账号不存在")[0]


def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS node_feedback_source(
               source TEXT PRIMARY KEY, memory TEXT UNIQUE REFERENCES node_memory,
               command TEXT UNIQUE, signature TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS node_memory_revision(
        memory TEXT REFERENCES node_memory, revision INTEGER, generation INTEGER, status TEXT,
        recorded REAL, reason TEXT, body TEXT, command TEXT UNIQUE, signature TEXT,
        PRIMARY KEY(memory,revision))""")
    db.execute("CREATE INDEX IF NOT EXISTS node_memory_owner ON node_memory(account)")
    db.execute("""CREATE TABLE IF NOT EXISTS node_selection(
        manifest TEXT PRIMARY KEY REFERENCES node_manifest, metadata TEXT NOT NULL)""")


def record(row):
    body = (
        json.loads(row["body"])
        if row["body"]
        else {
            "kind": "counterexample",
            "subject": "限时反例",
            "purpose": "all",
            "source": "本号人工登记",
            "workId": "",
            "branch": "",
            "evidence": "",
            "conditions": "",
            "exceptions": "",
            "counterexample": "",
        }
    )
    return {
        **body,
        "id": row["id"],
        "revision": row["revision"] or 1,
        "status": row["status"] or "active",
        "bindingGeneration": row["generation"] or 0,
        "text": row["text"],
        "start": row["start"],
        "end": row["end"],
    }


def records(db, account, key=None):
    sql = """SELECT m.*, r.revision,r.generation,r.status,r.body FROM node_memory m
         LEFT JOIN node_memory_revision r ON r.memory=m.id AND r.revision=(
            SELECT MAX(revision) FROM node_memory_revision WHERE memory=m.id)
         WHERE m.account=?"""
    args = [account]
    if key:
        sql += " AND m.id=?"
        args.append(key)
    return [record(row) for row in db.execute(sql + " ORDER BY m.rowid DESC", args)]


def one(db, account, key):
    rows = records(db, account, key)
    if not rows:
        raise HTTPException(404, "本号无此经验")
    return rows[0]


def verify_source(db, account, item, purpose):
    if item.get("feedbackRef"):
        from .feedback_learning import verify

        verify(db, account, item["feedbackRef"])
    if not item.get("assetId"):
        return
    usage = "production" if purpose == "production" else "research"
    asset = sku.allow(db, item["assetId"], usage, account, whole=item.get("fragment") is None)
    if item.get("assetVersion", asset["version"]) != asset["version"]:
        raise HTTPException(409, "经验证据的素材版本已变化")
    if item.get("accessVersion") and item["accessVersion"] != asset_knowledge.access_version(db, asset):
        raise HTTPException(409, "经验证据或授权版本变化，请重新登记")
    if item.get("fragment") and not any(
        f["version"] == item["fragment"] for f in sku.fragments(db, item["assetId"], usage, account)
    ):
        raise HTTPException(403, "经验证据的片段已撤回或被替代")
    return asset["version"]


def unavailable(db, account, item, gen, purpose):
    if item["bindingGeneration"] not in (None, gen):
        return "账号绑定代次变化"
    if item["status"] == "forgotten":
        return STATES["forgotten"]
    try:
        verify_source(db, account, item, purpose)
    except HTTPException as exc:
        return exc.detail
    return ""


def reason(item, purpose, now):
    if purpose == "outbound":
        return "本号经验仅供内部使用"
    if item["status"] != "active":
        return STATES[item["status"]]
    if not item["start"] <= now < item["end"]:
        return "未到生效时间" if now < item["start"] else "有效期已过"
    if item["purpose"] not in ("all", purpose):
        return "不适用当前阶段"
    return ""


def scope(item):
    return tuple(item.get(k, "") for k in ("flowId", "workId", "branch"))


def conflicts(item, rows):
    if item["kind"] in ("episode", "counterexample"):
        return []
    return [
        other["id"]
        for other in rows
        if other["id"] != item["id"]
        and other["status"] == "active"
        and other["kind"] == item["kind"]
        and other["subject"].casefold() == item["subject"].casefold()
        and other["bindingGeneration"] == item["bindingGeneration"]
        and max(item["start"], other["start"]) < min(item["end"], other["end"])
        and other.get("flowId", "") == item.get("flowId", "")
        and (item["kind"] != "preference" or scope(item) == scope(other))
        and all(not item[k] or not other[k] or item[k] == other[k] for k in ("workId", "branch"))
        and (item["purpose"] == other["purpose"] or "all" in (item["purpose"], other["purpose"]))
    ]


def listing(db, account):
    gen = generation(db, account)
    rows = records(db, account)
    result = []
    from .feedback_learning import improvement_links, replacement

    links = {}
    if any(r.get("feedbackRef") and r["bindingGeneration"] == gen for r in rows):
        try:
            links = improvement_links(db, account)
        except HTTPException:
            links = None
    affected = {}
    for manifest in db.execute(
        "SELECT id,work,branch,refs FROM node_manifest WHERE account=? ORDER BY rowid DESC", (account,)
    ):
        for ref in json.loads(manifest["refs"]):
            if ref["kind"] == "memory":
                affected.setdefault(ref["key"], []).append(
                    {
                        "manifestId": manifest["id"],
                        "work": manifest["work"],
                        "branch": manifest["branch"],
                        "revision": ref["version"],
                    }
                )
    for item in rows:
        hidden = unavailable(db, account, item, gen, "research")
        history = [
            dict(r)
            for r in db.execute(
                """SELECT revision, recorded, status, reason, command FROM
            node_memory_revision WHERE memory=? ORDER BY revision DESC""",
                (item["id"],),
            )
        ]
        if item.get("feedbackRef") and item["bindingGeneration"] == gen:
            downstream = links.get(item["id"], []) if links is not None else None
        else:
            downstream = []
        if hidden:
            try:
                recovery = replacement(db, account, item)
            except HTTPException:
                recovery = None
            item = {k: item[k] for k in ("id", "revision", "status", "bindingGeneration", "start", "end", "flowId") if k in item}
            if recovery:
                item["recovery"] = recovery
            for event in history:
                event.pop("reason")
        else:
            item["conflicts"] = conflicts(item, rows)
        result.append(
            {
                **item,
                "history": history,
                "blocked": hidden,
                "improvements": downstream,
                "affected": affected.get(item["id"], []),
                "state": hidden or reason(item, item.get("purpose"), time.time()) or STATES["active"],
            }
        )
    return {"accountId": account, "bindingGeneration": gen, "records": result}


def append(db, item, revision, status, why, command=None, signature=None):
    body = {
        k: v
        for k, v in item.items()
        if k not in {"id", "start", "end", "status", "bindingGeneration", "revision", "text", "commandId"}
    }
    db.execute(
        "INSERT INTO node_memory_revision VALUES (?,?,?,?,?,?,?,?,?)",
        (
            item["id"],
            revision,
            item["bindingGeneration"],
            status,
            time.time(),
            why,
            json.dumps(body, ensure_ascii=False),
            command,
            signature,
        ),
    )


def change(db, account, data, key=None, *, immediate=False, feedback=None):
    gen = generation(db, account)
    if data.bindingGeneration != gen:
        raise HTTPException(409, "账号绑定已变化，请重新读取经验")
    body = data.model_dump(mode="json")
    if body.get("flowId") == "":
        body.pop("flowId")  # Preserve signatures from before workflow scoping.
    if feedback:
        body["feedbackRef"] = feedback
    command = str(data.commandId)
    signature = sha256(json.dumps([account, key, body, immediate], sort_keys=True).encode()).hexdigest()
    existing = db.execute("SELECT * FROM node_memory_revision WHERE command=?", (command,)).fetchone()
    if existing:
        if existing["signature"] != signature:
            raise HTTPException(409, "该操作已用于其他经验或内容")
        return {"id": existing["memory"], "revision": existing["revision"], "status": existing["status"]}
    if key is None:
        if not data.start.tzinfo or not data.end.tzinfo or data.end <= data.start:
            raise HTTPException(422, "请填写有效的经验起止时间及其时区")
        if data.fragment and not data.assetId:
            raise HTTPException(422, "片段需要绑定素材")
        if data.branch and not data.workId:
            raise HTTPException(422, "栏目分支需要指定工作")
        if data.supersedes:
            prior = one(db, account, str(data.supersedes))
            if prior["status"] != "active" or prior["bindingGeneration"] != gen or prior["kind"] != data.kind:
                raise HTTPException(409, "只能替代同代次同类生效记录")
            if scope(prior) != scope(body) or prior["purpose"] != data.purpose:
                raise HTTPException(409, "仅能替代同一范围和阶段的经验。单篇例外请保留原偏好")
            body["priorRevision"] = prior["revision"]
        if data.assetId:
            body["assetVersion"] = verify_source(db, account, body, data.purpose)
            body["accessVersion"] = asset_knowledge.access_version(db, sku.current(db, body["assetId"]))
        item = {**body, "id": str(uuid4())}
        db.execute(
            "INSERT INTO node_memory VALUES(?,?,?,?,?)",
            (item["id"], account, data.text, data.start.timestamp(), data.end.timestamp()),
        )
        rev, status, why = 1, "active" if immediate else "candidate", "人工登记"
    else:
        item = one(db, account, key)
        if item["revision"] != data.revision or item["bindingGeneration"] not in (None, gen):
            raise HTTPException(409, "经验已变化，请核对最新版本")
        rev, why = data.revision + 1, data.reason
        if data.action == "challenge":
            verify_source(db, account, item, item["purpose"])
            item["counterexample"] = "；".join(filter(None, (item.get("counterexample"), why)))
            if len(item["counterexample"]) > 2000:
                raise HTTPException(422, "反例过长，请缩短本次依据或另提修订")
            why = "收到反例，隔离待复核：" + why
        status = {
            "challenge": "suspended",
            "activate": "active",
            "withdraw": "withdrawn",
            "suspend": "suspended",
            "forget": "forgotten",
        }[data.action]
        allowed = {
            "active": {"candidate", "suspended"},
            "suspended": {"active"},
            "withdrawn": {"candidate", "active", "suspended"},
            "forgotten": {"withdrawn", "replaced"},
        }
        if item["status"] not in allowed[status]:
            raise HTTPException(409, "当前状态不允许此操作")
        if status == "active":
            verify_source(db, account, item, item["purpose"])
            if item["end"] <= time.time():
                raise HTTPException(409, "经验已过期，请重新登记")
            prior_id = item.get("supersedes")
            if set(conflicts(item, records(db, account))) - {prior_id}:
                raise HTTPException(409, "存在同主题冲突，请先核对生效项或明确替代关系")
            if prior_id and item["status"] == "candidate":
                prior = one(db, account, prior_id)
                if prior["revision"] != item["priorRevision"] or prior["status"] != "active":
                    raise HTTPException(409, "待替代的经验已有新决定")
                if item["start"] > time.time():
                    raise HTTPException(409, "请到生效时间再确认替代")
                append(db, prior, prior["revision"] + 1, "replaced", "由 " + key + " 替代")
        if status == "forgotten":
            db.execute("UPDATE node_memory SET text='' WHERE id=?", (key,))
            db.execute("UPDATE node_memory_revision SET body='{}',reason='' WHERE memory=?", (key,))
            item = {"id": key, "bindingGeneration": gen}
            why = "已清除本号经验内容与历史备注"
    append(db, item, rev, status, why, command, signature)
    return {"id": item["id"], "revision": rev, "status": status}


def read(db, account, ref, purpose):
    item = one(db, account, ref["key"])
    error = unavailable(db, account, item, generation(db, account), purpose) or reason(
        item, purpose, time.time()
    )
    if error or item["revision"] != ref["version"]:
        raise HTTPException(403, error or "经验版本已变化")
    if item["kind"] == "counterexample" and not item["evidence"]:
        return item["text"]
    parts = [item["subject"] + " · " + item["text"]]
    for key, label in (
        ("conditions", "条件"),
        ("exceptions", "例外"),
        ("counterexample", "反例"),
        ("source", "来源"),
        ("evidence", "依据"),
    ):
        if item[key]:
            parts.append(label + "：" + item[key])
    return "；".join(parts)


def select(db, account, purpose, work, branch, query, budget, gen, pinned=None, flow_id=""):
    choices, omitted = [], []
    terms = set(re.findall(r"[\w-]+", query.casefold()))
    now = time.time()
    preferences = {}
    for item in records(db, account):
        if item.get("flowId") and item["flowId"] != flow_id:
            continue
        if item["status"] == "forgotten":
            continue
        ref = dict(
            kind="memory", key=item["id"], version=item["revision"], field=KINDS[item["kind"]], owner=account
        )
        skip = reason(item, purpose, now)
        if (item["workId"] and item["workId"] != work) or (item["branch"] and item["branch"] != branch):
            skip = "仅适用于其他工作或分支"
        # An automatic step without new search terms preserves the original inclusion boundary.
        if not skip and pinned is not None and item["id"] not in pinned:
            skip = "未入选原检索清单"
        skip = skip or unavailable(db, account, item, gen, purpose)
        if skip:
            omitted.append({**ref, "reason": skip})
            continue
        text = " ".join(item[k] for k in ("subject", "text", "conditions", "evidence")).casefold()
        hits = sum(t in text for t in terms)
        if terms and not hits and item["kind"] in ("episode", "method"):
            omitted.append({**ref, "reason": "未命中检索词"})
            continue
        ref.update(
            validFrom=item["start"],
            validUntil=item["end"],
            scope=item["purpose"],
            evidenceAsset=item.get("assetId"),
            fragment=item.get("fragment"),
            hits=hits,
        )
        priority = 0
        if item["kind"] == "preference":
            # A narrower preference shadows its default only while usable in this exact context.
            priority = (4 if item["branch"] else 2 if item["workId"] else 0) + bool(item.get("flowId"))
            subject = item["subject"].casefold()
            previous = preferences.get(subject)
            if previous:
                if priority <= previous[0]:
                    omitted.append({**ref, "reason": "已采用更具体的偏好"})
                    continue
                choices.remove(previous[1])
                omitted.append({**previous[1][1], "reason": "已采用更具体的偏好"})
            ref["appliesTo"] = "本篇" if item["branch"] else "本工作" if item["workId"] else "本栏目" if item.get("flowId") else "本账号"
        entry = ((item["kind"] in ("fact", "preference"), priority, hits, bool(item["workId"])), ref)
        if item["kind"] == "preference":
            preferences[subject] = (priority, entry)
        choices.append(entry)
    choices.sort(key=lambda pair: pair[0], reverse=True)
    omitted.extend({**r, "reason": "超出本阶段经验条数"} for _, r in choices[budget:])
    return [r for _, r in choices[:budget]], omitted
