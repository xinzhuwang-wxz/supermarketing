"""Reader samples and manually reviewed replies, scoped to the publication ledger."""

from datetime import date
import csv
import io
import json
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import community_topics as topics
from .feedback_observations import Feedback, checksum, encoded, now
from .marketing_signals import stored_signal_revision
from .operating_accounts_api import selected_account


class Scope(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    accountId: UUID
    bindingGeneration: int = Field(ge=0, strict=True)
    actor: str = Field(min_length=1, max_length=100)


class TopicResearch(Scope):
    groupId: str = Field(pattern="^[0-9a-f]{64}$")
    digest: str = Field(pattern="^[0-9a-f]{64}$")
    start: date | None = None
    end: date | None = None
    reason: str = Field(min_length=1, max_length=500)


class Import(Scope):
    name: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=1000000)
    question: str = Field(min_length=1, max_length=500)
    coverage: str = Field(min_length=1, max_length=500)


class Decision(Scope):
    revision: int = Field(ge=1, strict=True)
    action: Literal[
        "classify", "draft", "review", "research", "correct", "withdraw", "receipt", "tutorial"
    ]
    reason: str = Field(min_length=1, max_length=500)
    body: str = Field(default="", max_length=4000)
    topic: str = Field(default="", max_length=200)
    counterexample: bool = False


def parse(req, pid, pub):
    raw = req.content.lstrip("\ufeff")
    try:
        suffix = req.name.lower().split(".")[-1]
        if len(raw.encode("utf-8")) > 1000000:
            raise HTTPException(422, "每个评论文件最多 1 MB")
        if suffix == "txt":
            rows = raw.splitlines()
        elif suffix == "csv":
            rows = list(csv.DictReader(io.StringIO(raw), strict=True))
        elif suffix == "json":
            rows = json.loads(raw)
            if isinstance(rows, dict):
                rows = rows.get("comments", rows.get("data"))
        else:
            raise ValueError
        if not isinstance(rows, list) or not 1 <= len(rows) <= 3000:
            raise ValueError
    except (ValueError, csv.Error, RecursionError):
        raise HTTPException(
            422, "请检查 TXT、CSV 或 JSON 格式，单次导入 1 至 3000 条"
        ) from None
    for i, row in enumerate(rows, 1):
        if isinstance(row, str):
            row = {"text": row}
        if not isinstance(row, dict) or None in row:
            raise HTTPException(422, f"第 {i} 条格式无效")

        def field(*keys):
            for k in keys:
                value = row.get(k)
                if value is not None and value != "":
                    if type(value) not in (str, int):
                        raise HTTPException(422, f"第 {i} 条的 {k} 格式无效")
                    return str(value).strip()
            return ""

        for key, expected in (
            ("accountId", str(req.accountId)),
            ("publicationId", pid),
            ("workLink", pub["workLink"]),
            ("作品链接", pub["workLink"]),
            ("作品编号", pid),
            ("账号编号", str(req.accountId)),
            ("account_id", str(req.accountId)),
            ("publication_id", pid),
            ("work_link", pub["workLink"]),
        ):
            if field(key) and field(key) != expected:
                raise HTTPException(409, f"第 {i} 条与所选账号或作品不一致")
        text = field("text", "content", "comment", "评论", "内容")
        if not text:
            yield None
            continue
        if len(text) > 4000:
            raise HTTPException(422, f"第 {i} 条超过 4000 字")
        item = dict(
            text=text,
            external=field("id", "commentId", "评论编号"),
            author=field("author", "作者"),
            time=field("time", "created_at", "timestamp", "评论时间", "时间"),
            quote=field("quote", "引用"),
            parent=field("parentId", "parent_id", "回复对象"),
        )
        topic = field("topic", "话题") or (
            "争议"
            if any(t in text for t in ("不同意", "失望", "退款", "差评", "投诉"))
            else "需求"
            if any(t in text for t in ("希望", "建议", "求教程", "想要"))
            else "问题"
            if any(t in text for t in ("?", "？", "如何", "怎么"))
            else "反馈"
        )
        if len(topic) > 200:
            raise HTTPException(422, f"第 {i} 条的话题超过 200 字")
        yield item, topic


def original_text(db, pub):
    if pub.get("actualText"):
        return pub["actualText"]
    if not pub.get("sameAsDelivered") or not pub.get("versionId"):
        return ""
    row = db.execute(
        """SELECT b.content FROM creative_file f JOIN creative_blob b ON b.digest=f.digest
           JOIN creative_version v ON v.id=f.version
           WHERE f.version=? AND f.key='body' AND f.digest=? AND v.account=? AND v.work=?""",
        (pub["versionId"], pub["actualBodySha256"], pub["accountId"], pub["workId"]),
    ).fetchone()
    return bytes(row[0]).decode("utf-8", errors="replace") if row else ""


def routes(directory, ideas=lambda: []):
    router = APIRouter(prefix="/api/community")
    store = Feedback(directory)

    def verify(request, account, generation=None):
        if selected_account(directory, request) != account:
            raise HTTPException(403, "请回到作品所属账号")
        current = directory.get(account)["bindingGeneration"]
        if generation is not None and current != generation:
            raise HTTPException(409, "账号绑定已变化，请重新读取评论")
        return current

    def prepare(db, account, pid):
        pub = store.publication(db, account, pid)
        db.execute(
            "CREATE TABLE IF NOT EXISTS community_batch(id TEXT PRIMARY KEY,pub TEXT,body TEXT)"
        )
        db.execute("""CREATE TABLE IF NOT EXISTS community_sample(id TEXT PRIMARY KEY,pub TEXT,key TEXT,
                   signature TEXT,body TEXT,UNIQUE(pub,key))""")
        db.execute("""CREATE TABLE IF NOT EXISTS community_change(sample TEXT,revision INTEGER,body TEXT,
                   PRIMARY KEY(sample,revision))""")
        return pub

    @router.get("/{pid}")
    def listing(pid: UUID, accountId: UUID, request: Request):
        account = str(accountId)
        generation = verify(request, account)
        linked = {
            item.get("_creation", {}).get("requestId"): item["id"]
            for item in ideas()
            if item.get("accountId") == account
        }
        with store.db() as db:
            pub = prepare(db, account, str(pid))
            samples = []
            for row in db.execute(
                "SELECT * FROM community_sample WHERE pub=? ORDER BY rowid DESC",
                (str(pid),),
            ):
                history = [
                    json.loads(r[0])
                    for r in db.execute(
                        "SELECT body FROM community_change WHERE sample=? ORDER BY revision",
                        (row["id"],),
                    )
                ]
                samples.append(
                    {
                        **json.loads(row["body"]),
                        "history": history,
                        "idea": linked.get(row["id"]),
                    }
                )
            batches = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT body FROM community_batch WHERE pub=? ORDER BY rowid DESC",
                    (str(pid),),
                )
            ]
            return dict(
                account=account,
                generation=generation,
                title=pub["actualTitle"],
                original=original_text(db, pub) if pub.get("bindingGeneration") == generation else "",
                simulation=pub.get("source") == "simulation",
                historical=pub.get("bindingGeneration") not in (None, generation),
                link=pub["workLink"],
                samples=samples,
                batches=batches,
            )

    @router.get("/{pid}/topics")
    def grouped(pid: UUID, accountId: UUID, request: Request, start: date | None = None, end: date | None = None):
        account = str(accountId)
        generation = verify(request, account)
        with store.db() as db:
            owner = topics.scope(prepare(db, account, str(pid)), account, generation)
            result = topics.view(db, owner, start, end)
            verify(request, account, generation)
            return result

    @router.post("/{pid}/topics/research")
    def research(pid: UUID, req: TopicResearch, request: Request):
        account = str(req.accountId)
        verify(request, account, req.bindingGeneration)
        with store.db() as db:
            owner = topics.scope(prepare(db, account, str(pid)), account, req.bindingGeneration)
            result = topics.research(db, owner, req)
            verify(request, account, req.bindingGeneration)
            return result

    @router.post("/{pid}/import")
    def ingest(pid: UUID, req: Import, request: Request):
        account, pid = str(req.accountId), str(pid)
        verify(request, account, req.bindingGeneration)
        with store.db() as db:
            pub = prepare(db, account, pid)
            if pub.get("bindingGeneration") not in (None, req.bindingGeneration):
                raise HTTPException(409, "作品原绑定已变化，仅可查阅历史评论")
            bid = checksum([pid, req.model_dump(mode="json")])
            prior = db.execute(
                "SELECT body FROM community_batch WHERE id=?", (bid,)
            ).fetchone()
            if prior:
                return {**json.loads(prior[0]), "replayed": True}
            batch = {
                **req.model_dump(mode="json", exclude={"content"}),
                "id": bid,
                "received": now(),
                "simulation": pub.get("source") == "simulation",
                "added": 0,
                "duplicates": 0,
                "missingText": 0,
                "sampleIds": [],
            }
            for parsed in parse(req, pid, pub):
                if parsed is None:
                    batch["missingText"] += 1
                    continue
                raw, topic = parsed
                sig = checksum(raw)
                key = "id:" + raw["external"] if raw["external"] else "body:" + sig
                old = db.execute(
                    "SELECT id,signature FROM community_sample WHERE pub=? AND key=?",
                    (pid, key),
                ).fetchone()
                if old:
                    if old["signature"] != sig:
                        raise HTTPException(
                            409, "同一评论编号已有不同内容，请在原评论登记更正"
                        )
                    batch["duplicates"] += 1
                    batch["sampleIds"].append(old["id"])
                    continue
                sid = str(uuid4())
                item = {
                    **raw,
                    "topic": topic,
                    "id": sid,
                    "batch": bid,
                    "revision": 1,
                    "reply": "",
                    "status": "new",
                    "counterexample": False,
                }
                db.execute(
                    "INSERT INTO community_sample VALUES(?,?,?,?,?)",
                    (sid, pid, key, sig, encoded(item)),
                )
                batch["added"] += 1
                batch["sampleIds"].append(sid)
            db.execute(
                "INSERT INTO community_batch VALUES(?,?,?)", (bid, pid, encoded(batch))
            )
            return batch

    @router.post("/{pid}/{sid}/decide")
    def decide(pid: UUID, sid: UUID, req: Decision, request: Request):
        account, pid, sid = str(req.accountId), str(pid), str(sid)
        verify(request, account, req.bindingGeneration)
        with store.db() as db:
            pub = prepare(db, account, pid)
            if pub.get("bindingGeneration") not in (None, req.bindingGeneration):
                raise HTTPException(409, "作品原绑定已变化，仅可查阅历史评论")
            row = db.execute(
                "SELECT body FROM community_sample WHERE id=? AND pub=?", (sid, pid)
            ).fetchone()
            if not row:
                raise HTTPException(404, "找不到原评论")
            item = json.loads(row[0])
            batch = db.execute(
                "SELECT body FROM community_batch WHERE id=? AND pub=?", (item["batch"], pid)
            ).fetchone()
            original = json.loads(batch[0]) if batch else {}
            if original.get("accountId") != account or original.get("bindingGeneration") != req.bindingGeneration:
                raise HTTPException(409, "评论原批次绑定已变化，仅可查阅")
            if item["revision"] != req.revision or item["status"] == "withdrawn":
                raise HTTPException(409, "评论已变化或撤回，请刷新核对")
            action = req.action
            if (
                action in ("review", "receipt", "draft")
                and item["status"] == "reported"
            ):
                raise HTTPException(409, "本条已有人工回执，请先核对原记录")
            if (
                action in ("review", "receipt")
                and item.get("draftGeneration") != req.bindingGeneration
            ):
                raise HTTPException(409, "绑定代次变化，请重新保存和核对拟答")
            if action in ("draft", "correct", "receipt") and not req.body:
                raise HTTPException(422, "请填写对应的文本或回执")
            if action == "classify":
                if not req.topic:
                    raise HTTPException(422, "请填写话题")
                item.update(topic=req.topic, counterexample=req.counterexample)
            elif action == "tutorial":
                original_text_value = original_text(db, pub)
                if not original_text_value or pub.get("bindingGeneration") != req.bindingGeneration:
                    raise HTTPException(409, "缺少可核对的原作品正文")
                if len([line for line in req.body.splitlines() if line.strip()]) < 2:
                    raise HTTPException(422, "请分行填写至少两步教程")
                item["tutorial"] = dict(
                    content=req.body, source=pub["publicationId"], versionId=pub.get("versionId"),
                    manuscriptId=pub.get("manuscriptId"), manuscriptVariantId=pub.get("manuscriptVariantId"),
                    manuscriptRevision=pub.get("manuscriptRevision"),
                    commentId=sid, commentRevision=req.revision, comment=item["text"],
                    textDigest=checksum(original_text_value), actor=req.actor, at=now(),
                    revision=item.get("tutorial", {}).get("revision", 0) + 1,
                )
            elif action == "draft":
                item.update(
                    reply=req.body,
                    status="draft",
                    draftGeneration=req.bindingGeneration,
                )
            elif action == "review":
                if item["status"] != "draft" or item["reply"] != req.body:
                    raise HTTPException(409, "请先保存最新拟答后再核对")
                item["status"] = "reviewed"
            elif action == "receipt":
                if item["status"] != "reviewed":
                    raise HTTPException(409, "须先核对拟答")
                item.update(status="reported", receipt=req.body)
            elif action in ("correct", "withdraw"):
                if item.get("tutorial"):
                    item["tutorial"]["stale"] = True
                item.update(
                    status="withdrawn" if action == "withdraw" else "new", reply=""
                )
                if action == "correct":
                    item["text"] = req.body
            elif action == "research" and item.get("signal"):
                raise HTTPException(409, "已有关联信号，请查回原记录")
            if (
                action == "research"
                or action in ("correct", "withdraw", "classify")
                and item.get("signal")
            ):
                key = "community:" + sid
                if not item.get("signal"):
                    item["signal"] = str(uuid4())
                    db.execute(
                        "INSERT INTO signal VALUES(?,?,?,NULL,NULL,?)",
                        (item["signal"], "feedback", key, str(uuid4())),
                    )
                    db.execute(
                        "INSERT INTO signal_owner VALUES(?,?,?)",
                        (item["signal"], account, req.bindingGeneration),
                    )
                item["signalVersion"] = item.get("signalVersion", 0) + 1
                payload = stored_signal_revision(
                    dict(
                        source="feedback",
                        key=key,
                        revision=item["signalVersion"],
                        observed=None,
                        commentTime=item["time"],
                        withdrawn=action == "withdraw",
                        sourceDescription=(
                            "演练 · " if pub.get("source") == "simulation" else ""
                        )
                        + "人工导入评论 · "
                        + item["topic"],
                        simulation=pub.get("source") == "simulation",
                        purpose="research",
                        evidence=item["text"]
                        if action != "withdraw"
                        else "评论已撤回，停止引用",
                        publicationId=pid,
                        sourceWork=pub.get("workId"),
                        gap="请核实评论语境与时间",
                        counterexample=item["text"]
                        if item["counterexample"] and action != "withdraw"
                        else "",
                    )
                )
                db.execute(
                    "INSERT INTO revision VALUES(?,?,?,?)",
                    (item["signal"], item["signalVersion"], encoded(payload), now()),
                )
                if action == "withdraw":
                    db.execute(
                        "UPDATE opportunity SET state='closed' WHERE signal=?",
                        (item["signal"],),
                    )
            if action in ("withdraw", "correct", "classify"):
                topics.adjust(db, topics.scope(pub, account, req.bindingGeneration), item, req)
            item["revision"] += 1
            event = {
                **req.model_dump(mode="json", exclude={"body"}),
                "at": now(),
                "before": json.loads(row[0])["text"],
                "body": req.body
                if action in ("draft", "review", "correct", "receipt", "tutorial")
                else "",
                "publicationId": pid,
                "commentId": sid,
                "simulation": pub.get("source") == "simulation",
            }
            db.execute(
                "INSERT INTO community_change VALUES(?,?,?)",
                (sid, item["revision"], encoded(event)),
            )
            db.execute(
                "UPDATE community_sample SET body=? WHERE id=?", (encoded(item), sid)
            )
            verify(request, account, req.bindingGeneration)
            return item

    return router
