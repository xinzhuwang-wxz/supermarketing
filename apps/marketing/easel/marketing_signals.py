"""Persist campaign briefs, inbound signal revisions and their business attribution."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, Field, model_validator
from . import sku_library, signal_events, content_strategy
from . import research_samples
from fastapi.responses import JSONResponse

Source = Literal["trend", "rss", "radar", "import", "batch", "reply", "feedback"]
State = Literal["accepted", "merged", "skipped", "research", "awaiting-material", "deferred", "closed"]


# Exact v1 JSON key, shared by deployed clients and immutable revision.payload bytes.
# Keep the stored key stable so a rolled-back service can still compare the original request.
LEGACY_SIGNAL_SOURCE_KEY = "provenance"


def _signal_fields(fields: dict) -> dict:
    normalized = dict(fields)
    if LEGACY_SIGNAL_SOURCE_KEY in normalized:
        legacy = normalized.pop(LEGACY_SIGNAL_SOURCE_KEY)
        if "sourceDescription" in normalized and normalized["sourceDescription"] != legacy:
            raise ValueError("新旧来源说明不一致，请核对原始记录")
        normalized["sourceDescription"] = legacy
    return normalized


def stored_signal_revision(fields: dict) -> dict:
    """Produce the original single-value storage shape without changing caller data."""
    stored = _signal_fields(fields)
    if "sourceDescription" in stored:
        stored[LEGACY_SIGNAL_SOURCE_KEY] = stored.pop("sourceDescription")
    return stored


def _read_revision(payload: str) -> dict:
    try:
        fields = json.loads(payload)
        if not isinstance(fields, dict):
            raise ValueError
        return _signal_fields(fields)
    except ValueError:
        raise HTTPException(409, "信号修订记录的来源或格式冲突，请核对原记录") from None


def _public_revision(payload: str) -> dict:
    fields = _read_revision(payload)
    if "sourceDescription" in fields:
        fields[LEGACY_SIGNAL_SOURCE_KEY] = fields["sourceDescription"]
    return fields


def _ingest_payload(fields: dict) -> str:
    return json.dumps(stored_signal_revision(fields), sort_keys=True, ensure_ascii=False)


class Brief(BaseModel):
    writer: str = Field(default="", max_length=120)
    accountId: str | None = None
    bindingGeneration: int | None = Field(default=None, ge=0, strict=True)
    ideaRevision: int | None = Field(default=None, ge=1, strict=True)
    idea: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=2000)
    budget_cents: int = Field(ge=0, le=10**12)
    deadline: AwareDatetime
    success: str = Field(min_length=1, max_length=2000)
    audience: str = Field(default="", max_length=2000)
    facts: str = Field(default="", max_length=6000)
    deliverables: str = Field(default="", max_length=2000)


class CreateBrief(Brief):
    strategy: content_strategy.Origin | None = None


class Revise(Brief):
    expected_revision: int = Field(ge=1, strict=True)
    reason: str = Field(min_length=1, max_length=2000)
    accountId: str
    bindingGeneration: int = Field(ge=0, strict=True)


class Signal(BaseModel):
    research: research_samples.Sample | None = None
    accountId: str | None = None
    bindingGeneration: int | None = Field(default=None, ge=0, strict=True)
    causation: str | None = Field(default=None,min_length=1,max_length=64)
    source: Source
    key: str = Field(default="", max_length=400)
    revision: int = Field(ge=1, le=2**53-1)
    observed: AwareDatetime
    evidence: str = Field(default="", max_length=6000)
    sourceDescription: str = Field(default="", max_length=1000)
    purpose: Literal["research", "local-production"] = "research"
    campaign: UUID | None = None
    work: UUID | None = None
    gap: str = Field(default="", max_length=2000)
    counterexample: str = Field(default="", max_length=2000)

    @model_validator(mode="before")
    @classmethod
    def read_source_description(cls, value):
        return _signal_fields(value) if isinstance(value, dict) else value


class Target(BaseModel):
    campaign: UUID
    work: UUID | None = None


class Decision(BaseModel):
    expected_revision: int | None = Field(default=None, ge=0)
    accountId: str | None = None
    bindingGeneration: int | None = Field(default=None, ge=0)
    target: UUID | None = None
    brief_version: int | None = Field(default=None, ge=1)
    signal_version: int | None = Field(default=None, ge=1)
    angle: str = Field(default="", max_length=1000)
    expected_value: str = Field(default="", max_length=1000)
    state: State
    reason: str = Field(min_length=1, max_length=2000)


@contextmanager
def signal_database(root: Path):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / "signals.sqlite3", timeout=12)) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS campaign(id TEXT PRIMARY KEY,idea TEXT UNIQUE,title TEXT,goal TEXT,
            budget_cents INTEGER,deadline TEXT,success TEXT,brief_version INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS campaign_owner(
            campaign TEXT PRIMARY KEY REFERENCES campaign, account TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS work_ref(id TEXT PRIMARY KEY,campaign TEXT REFERENCES campaign,title TEXT);
        CREATE TABLE IF NOT EXISTS signal(id TEXT PRIMARY KEY,source TEXT,key TEXT,campaign TEXT REFERENCES campaign,
            work TEXT REFERENCES work_ref,clarification TEXT,UNIQUE(source,key));
        CREATE TABLE IF NOT EXISTS signal_owner(
            signal TEXT PRIMARY KEY REFERENCES signal, account TEXT NOT NULL, generation INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS source_reference(signal TEXT PRIMARY KEY REFERENCES signal,kind TEXT,
            producer TEXT,identity TEXT,digest TEXT,fetched TEXT,checked TEXT);
        CREATE TABLE IF NOT EXISTS revision(signal TEXT REFERENCES signal,ordinal INTEGER,payload TEXT,
            received TEXT,PRIMARY KEY(signal,ordinal));
        CREATE TABLE IF NOT EXISTS opportunity(id TEXT PRIMARY KEY,signal TEXT UNIQUE REFERENCES signal,
            state TEXT NOT NULL DEFAULT 'research');
        CREATE TABLE IF NOT EXISTS decision_context(
            decision INTEGER PRIMARY KEY REFERENCES decision,account TEXT,generation INTEGER,
            signal_version INTEGER,brief_version INTEGER,target TEXT REFERENCES opportunity,angle TEXT,expected_value TEXT);
        CREATE TABLE IF NOT EXISTS decision(id INTEGER PRIMARY KEY,opportunity TEXT REFERENCES opportunity,
            state TEXT,reason TEXT,changed TEXT);
        """ + signal_events.SCHEMA + content_strategy.SCHEMA)
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db


QUESTION_PREFIX = "feedback-question:"


def visible_batches(root, viewer, event=None):
    """Apply the SKU event rule, including grants inherited from source materials."""
    path = root / "sku-library.sqlite3"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "event" not in tables:
            return []
        query = ("SELECT e.id,e.batch,e.kind,t.observed FROM event e LEFT JOIN event_clock t ON t.event=e.id"
                 if "event_clock" in tables else "SELECT e.id,e.batch,e.kind,NULL AS observed FROM event e")
        result = []
        for row in db.execute(query + " WHERE (? IS NULL OR e.id=?) ORDER BY e.rowid", (event, event)):
            for asset in db.execute("SELECT id FROM asset WHERE batch=?", (row["batch"],)):
                acl = sku_library.access_snapshot(db, asset[0])
                if acl["visibility"] == "workspace" or viewer in acl["readers"]:
                    result.append(dict(row))
                    break
        return result


def _campaign_scope(db, ideas, viewer):
    """Private briefs remain private after deleting the source idea.

    An explicit allocation exposes that job and its originating signal, not
    unrelated assignments or other private signals under the same brief.
    """
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    origins = {i["id"]: i.get("accountId") for i in ideas()}
    owners = dict(db.execute("SELECT campaign,account FROM campaign_owner")) if "campaign_owner" in tables else {}
    private = {
        cid for cid, idea in db.execute("SELECT id,idea FROM campaign")
        if (owner := owners.get(cid) or origins.get(idea)) and owner != viewer
    }
    assigned = {}
    if viewer and private and "allocation_work" in tables:
        for campaign, work, signal in db.execute(
            """SELECT r.campaign, w.id, o.signal FROM allocation_work w
            JOIN work_ref r ON r.id=w.id JOIN opportunity o ON o.id=w.opportunity
            WHERE w.account=?""", (viewer,)
        ):
            if campaign in private:
                assigned[work] = (campaign, signal)
    return private, assigned


def signal_owners(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='signal_owner'").fetchone():
        return {}
    return {sid: (owner or None, generation) for sid, owner, generation in
            db.execute("SELECT signal,account,generation FROM signal_owner")}


def preserve_campaign_owner(db, idea):
    """Retain campaign ownership in the transaction that retires the idea's commands."""
    if idea.get("accountId"):
        db.execute("INSERT OR IGNORE INTO campaign_owner SELECT id,? FROM campaign WHERE idea=?",
                   (idea["accountId"], idea["id"]))


def private_question_guard(directory, ideas=lambda: []):
    """Apply source visibility to direct signal and opportunity URLs as well as listings."""
    from .operating_accounts_api import selected_account

    def check(request: Request):
        oid, sid = request.path_params.get("oid"), request.path_params.get("sid")
        path = directory.root / "signals.sqlite3"
        if (not oid and not sid) or not path.is_file():
            return
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            query = ("SELECT s.key,s.source FROM signal s JOIN opportunity o ON o.signal=s.id WHERE o.id=?"
                     if oid else "SELECT key,source FROM signal WHERE id=?")
            key = db.execute(query,(str(oid or sid),)).fetchone()
            if key:
                viewer = selected_account(directory, request)
                private, assigned = _campaign_scope(db, ideas, viewer)
                signal = db.execute("SELECT id,campaign FROM signal WHERE key=? AND source=?", key).fetchone()
                if signal[1] in private and (signal[1],signal[0]) not in assigned.values():
                    raise HTTPException(404, "当前账号没有该活动的工作")
                owner = signal_owners(db).get(signal[0])
                if owner and owner != (viewer, directory.get(viewer)["bindingGeneration"] if viewer else 0):
                    raise HTTPException(404, "当前账号没有该信号或机会")
            if key and key[1] == "batch" and not visible_batches(directory.root, selected_account(directory, request), key[0]):
                raise HTTPException(404, "当前账号没有该批次信号或机会")
            if key and key[0].startswith(QUESTION_PREFIX):
                owner = db.execute("SELECT account FROM feedback_question WHERE id=?",
                                   (key[0][len(QUESTION_PREFIX):],)).fetchone()
                if not owner or owner[0]!=selected_account(directory,request):
                    raise HTTPException(404,"当前账号没有该读者信号或机会")
    return check


def routes(root: Path, ideas, radar, active=lambda request: None, *, directory=None, trend_snapshot=None):
    router = APIRouter(prefix="/api/marketing-signals")

    def database():
        return signal_database(root)

    if directory is not None:
        router.include_router(content_strategy.routes(database, directory, active))

    def context(viewer):
        return (viewer, directory.get(viewer)["bindingGeneration"] if viewer and directory else 0)

    def now():
        return datetime.now(timezone.utc).isoformat()

    def target(db, campaign, work):
        if work:
            found = db.execute("SELECT campaign FROM work_ref WHERE id=?", (str(work),)).fetchone()
            if not found or (campaign and found[0] != str(campaign)):
                raise HTTPException(409, "工作和活动归属不一致")
            return found[0], str(work)
        if campaign and not db.execute("SELECT 1 FROM campaign WHERE id=?", (str(campaign),)).fetchone():
            raise HTTPException(404, "找不到目标活动")
        return str(campaign) if campaign else None, None

    def register_target(db, signal_id, campaign, work):
        db.execute("UPDATE signal SET campaign=?,work=? WHERE id=?", (campaign, work, signal_id))
        if work and _table(db,"allocation_work") and db.execute(
                "SELECT 1 FROM allocation_work WHERE id=?",(work,)).fetchone():
            # An explicit follow-up belongs to its existing branch; it does not
            # compete for another production slot as a separate opportunity.
            return
        db.execute("INSERT OR IGNORE INTO opportunity(id,signal) VALUES(?,?)", (str(uuid4()), signal_id))

    def sources(viewer, generation=None):
        batches = visible_batches(root, viewer)
        scopes = getattr(radar, "scopes", radar)
        if hasattr(scopes, "for_account"):
            overview = scopes.for_account(viewer, generation).overview()
        elif not viewer and radar is not None:
            overview = radar.overview()
        else:
            overview = {"accounts": [], "leads": []}
        leads = [{"id": lead["uid"], "title": lead["title"], "observer": lead["platform"] + "/" + lead["account"],
                  "origin": lead["source"], "url":lead.get("url"), "observed": datetime.fromtimestamp(lead["published"],timezone.utc).isoformat(),
                  "evidence": lead["text"]} for lead in overview["leads"]]
        return {"batches": batches, "radar": leads, "radar_status": [
            {"name": a["label"] or a["account"], "status": a["status"]} for a in overview["accounts"]]}

    from . import source_references
    from . import campaign_review
    campaign_review.register(router,root,database,ideas,active,context,_overview)
    def continue_batch(db, viewer, event, sid):
        # Resolve the parent from the sealed manifest, never from a client-selected campaign.
        visible = {item["id"] for item in visible_batches(root,viewer)}
        if event not in visible:
            raise HTTPException(404, "当前账号无法读取补件")
        with closing(sqlite3.connect((root/"sku-library.sqlite3").resolve().as_uri()+"?mode=ro",uri=True)) as sku:
            parent = sku.execute("""SELECT p.id,m.owner,m.generation FROM event e
                JOIN batch_plan m ON m.batch=e.batch JOIN event p ON p.batch=json_extract(m.settings,'$.supplement')
                WHERE e.id=? AND p.id!=e.id""", (event,)).fetchone()
        if not parent or parent[0] not in visible or (parent[1],parent[2] or 0)!=context(viewer):
            raise HTTPException(409, "请用登记补件的原账号和绑定核对两批素材")
        origin = db.execute("SELECT * FROM signal WHERE source='batch' AND key=?", (parent[0],)).fetchone()
        if not origin or not origin["campaign"] or origin["campaign"] in _campaign_scope(db,ideas,viewer)[0]:
            raise HTTPException(409, "请先在当前账号确认原批次的活动归属")
        if signal_owners(db).get(origin["id"],context(viewer))!=context(viewer):
            raise HTTPException(404, "当前账号没有原批次信号")
        _require_current_source(db,origin["id"])
        campaign, work = origin["campaign"], origin["work"]
        signal_events.verify_work_target(db,work,campaign,viewer)
        current = db.execute("SELECT campaign,work FROM signal WHERE id=?",(sid,)).fetchone()
        if current[0] and tuple(current)!=(campaign,work):
            raise HTTPException(409, "补件已有其他目标，请核对原归属")
        if work and viewer:
            db.execute("INSERT OR IGNORE INTO signal_owner VALUES(?,?,?)",(sid,*context(viewer)))
        register_target(db,sid,campaign,work)

    source_references.routes(router,database,ideas,active,context,sources,trend_snapshot,continue_batch)

    @router.get("/sources")
    def source_list(request: Request):
        return sources(active(request))

    @router.get("")
    def listing(request: Request):
        with database() as db:
            viewer = active(request)
            return _overview(db, root, ideas, viewer, context(viewer)[1])

    @router.post("/research/topic")
    def research_topic(selection: research_samples.Selection, request: Request):
        viewer = active(request)
        owner = context(viewer)
        with database() as db:
            signals = _overview(db, root, ideas, viewer, owner[1])["signals"]
            return research_samples.prepare_topic(selection, signals, owner)

    @router.post("/campaigns/{cid}/revisions")
    def revise(cid: UUID, b: Revise, request: Request):
        viewer = active(request)
        if (b.accountId or None, b.bindingGeneration) != context(viewer):
            raise HTTPException(409, "账号或绑定已变化，请重新核对活动")
        with database() as db:
            current = db.execute("SELECT * FROM campaign WHERE id=? AND idea=?", (str(cid), b.idea)).fetchone()
            if not current or str(cid) in _campaign_scope(db, ideas, viewer)[0]:
                raise HTTPException(404, "当前账号无法修订此活动")
            if current["brief_version"] != b.expected_revision:
                raise HTTPException(409, "简报已有更新，请刷新后比较版本")
            if not all(v.strip() for v in (b.reason,b.goal,b.success)):
                raise HTTPException(422, "请填写目标、成功判据和修订原因")
            if _table(db, "allocation_reservation"):
                reserved = db.execute("SELECT COALESCE(SUM(cents),0) FROM allocation_reservation WHERE campaign=?", (str(cid),)).fetchone()[0]
                if b.budget_cents < reserved:
                    raise HTTPException(409, "预算低于已预留金额，请先调整原分配")
            fields = {key:getattr(b,key) for key in BRIEF_FIELDS}
            fields["deadline"] = b.deadline.isoformat()
            return save_brief(db, current, fields, b.reason.strip(), viewer, b.bindingGeneration,writer=b.writer)

    @router.post("/campaigns")
    def campaign(b: CreateBrief, request: Request):
        idea = next((x for x in ideas() if x["id"] == b.idea), None)
        if not idea or (idea.get("accountId") and idea["accountId"] != active(request)):
            raise HTTPException(404, "选题不存在")
        if b.accountId is not None and b.accountId != (active(request) or ""):
            raise HTTPException(403, "请回到原账号确认活动")
        if b.bindingGeneration is not None and b.bindingGeneration != context(active(request))[1]:
            raise HTTPException(409, "账号已换绑，请重新核对活动")
        if b.ideaRevision is not None and b.ideaRevision != idea.get("revision", 1):
            raise HTTPException(409, "选题已修改，请重新核对后建立活动")
        with database() as db:
            existing = db.execute("SELECT * FROM campaign WHERE idea=?", (b.idea,)).fetchone()
            values = (b.goal, b.budget_cents, b.deadline.isoformat(), b.success)
            if existing:
                if any(_brief(db,existing)[k] != getattr(b,k) for k in EXTRA) or tuple(existing[k] for k in ("goal","budget_cents","deadline","success")) != values:
                    raise HTTPException(409, "该选题已建立不同简报")
                content_strategy.link(db, directory, idea, b, existing["id"], replay=True)
                return {"id":existing["id"]}
            cid = str(uuid4())
            db.execute("INSERT INTO campaign(id,idea,title,goal,budget_cents,deadline,success) VALUES(?,?,?,?,?,?,?)",
                       (cid,b.idea,idea["title"],*values))
            content_strategy.link(db, directory, idea, b, cid)
            baseline = db.execute("SELECT * FROM campaign WHERE id=?", (cid,)).fetchone()
            save_brief(db, baseline, {k:getattr(b,k) for k in EXTRA}, "建立活动", *context(active(request)), initial=True,writer=b.writer)
            if idea.get("accountId"):
                db.execute("INSERT INTO campaign_owner VALUES(?,?)", (cid,idea["accountId"]))
            db.execute("INSERT INTO work_ref VALUES(?,?,?)",(str(uuid4()),cid,idea["title"]))
            return {"id":cid}

    @router.get("/{sid}/events")
    def event_history(sid:UUID,request:Request):
        viewer=active(request)
        with database() as db:
            generation=context(viewer)[1]
            visible=_overview(db,root,ideas,viewer,generation)
            source=next((s for s in visible["signals"] if s["id"]==str(sid)),None)
            if not source:
                raise HTTPException(404,"当前范围没有此事件")
            private=source["key"].startswith(QUESTION_PREFIX) or bool(viewer and source["id"] in signal_owners(db))
            scope="account" if private else "asset" if source["source"]=="batch" else "campaign" if source["campaign"] else "workspace"
            entries=[signal_events.envelope(db,source,r,scope,_read_revision(r["payload"])) for r in db.execute(
                 "SELECT * FROM revision WHERE signal=? ORDER BY ordinal DESC",(str(sid),))]
            return {"signal":str(sid),"opportunity":next((o["id"] for o in visible["opportunities"] if o["signal"]==str(sid)),None),
                    "current":entries[0]["id"] if entries else None,"events":entries}

    @router.post("/ingest")
    def ingest(s: Signal, request: Request):
        if s.key.startswith(("ref:","community:")):
            raise HTTPException(409,"请从原来源刷新引用")
        if s.key.startswith(QUESTION_PREFIX):
            raise HTTPException(409,"读者问题须从原作品反馈登记与处置")
        # Read the evidence, source description and observation time from the controlling ledger.
        viewer = active(request)
        if s.accountId is not None and s.accountId != (viewer or ""):
            raise HTTPException(403, "经营账号已变化，请回到原账号登记信号")
        viewer_key = context(viewer)
        if s.bindingGeneration is not None and (not viewer or s.bindingGeneration != viewer_key[1]):
            raise HTTPException(409, "经营账号已换绑，请重新核对信号来源")
        body = s.model_dump(mode="json",exclude={"campaign","work","accountId","bindingGeneration"})
        if s.research:
            s.research.prepare(s, viewer_key, body)
        else:
            body.pop("research", None)
            if s.key.startswith("sample:"):
                raise HTTPException(409, "请从原研究样本更正")
        if not s.key.strip():
            if s.source in {"radar","batch"}:
                raise HTTPException(422,"请指定原观察或封口批次编号")
            window=s.observed.astimezone(timezone.utc).isoformat()
            identity=[s.source,s.sourceDescription.strip(),s.evidence.strip(),window,s.purpose,
                      str(s.campaign or ""),str(s.work or ""),viewer_key]
            s.key="fingerprint:"+signal_events.digest(json.dumps(identity,ensure_ascii=False))
            body.update(key=s.key,observed=window,identityMethod="evidence-time-scope/v1")
        elif s.key.startswith("fingerprint:"):
            raise HTTPException(409,"请使用原来源内容和时间重试无编号事件")
        if s.causation is None:
            body.pop("causation",None)
        if s.source in {"trend","rss","radar"} and s.purpose!="research":
            raise HTTPException(403,"公开研究或雷达观察只允许研究用途")
        if s.source in {"radar","batch"}:
            viewer = active(request)
            items = sources(viewer,s.bindingGeneration)["radar"] if s.source == "radar" else visible_batches(root, viewer, s.key)
            item=next((i for i in items if i["id"]==s.key),None)
            if not item:
                raise HTTPException(403,"当前来源为空、受限或未封口")
            if s.source=="radar":
                body.update(evidence=item["evidence"], sourceDescription="第三方观察/"+item["observer"]+"/"+item["origin"],
                            observed=item["observed"])
            else:
                body.update(evidence=item["batch"], sourceDescription="SKU 素材封口事件/"+item["id"], observed=item["observed"])
        if not body["evidence"].strip() or not body["sourceDescription"].strip():
            raise HTTPException(422,"信号缺少有效证据或出处")
        with database() as db:
            campaign_id,work_id=target(db,s.campaign,s.work)
            private, _ = _campaign_scope(db,ideas,active(request))
            saved=db.execute("SELECT * FROM signal WHERE source=? AND key=?",(s.source,s.key)).fetchone()
            if saved and db.execute("SELECT 1 FROM source_reference WHERE signal=?",(saved["id"],)).fetchone() and not db.execute("SELECT 1 FROM revision WHERE signal=? AND ordinal=?",(saved["id"],s.revision)).fetchone():
                raise HTTPException(409,"已登记来源引用，请从原信号刷新")
            if saved and signal_owners(db).get(saved["id"],viewer_key) != viewer_key:
                raise HTTPException(409, "该来源编号已被占用，请核对来源")
            if campaign_id in private or (saved and saved["campaign"] in private):
                raise HTTPException(404,"当前账号没有该活动或信号")
            if saved and campaign_id and saved["campaign"] and (campaign_id,work_id)!=(saved["campaign"],saved["work"]):
                raise HTTPException(409,"同一来源已归属另一活动或工作")
            sid=saved["id"] if saved else str(uuid4())
            trigger=None
            if s.causation is not None:
                body["causation"]=signal_events.validate_cause(db,s.causation,campaign_id,work_id,viewer_key,private,signal_owners(db))
                if saved and body["causation"]==f"{sid}:{s.revision}":
                    raise HTTPException(409,"事件不能引用自身")
            if not saved and (s.causation or _table(db,"signal_coalesced")):
                alias=signal_events.alias(db,body,viewer_key,campaign_id,work_id)
                if alias:
                    if not alias["identical"]:
                        raise HTTPException(409,"已合并的来源事件与本次内容不符")
                    signal_events.replay(db,alias["signal"],alias["ordinal"],now())
                    return {"id":alias["signal"],"duplicate":True}
                if s.causation:
                    trigger,original=signal_events.prior_trigger(db,body,campaign_id,work_id,viewer_key)
                    if original:
                        signal_events.alias(db,body,viewer_key,campaign_id,work_id,original)
                        signal_events.replay(db,*original,now())
                        return {"id":original["signal"],"duplicate":True}
            payload = _ingest_payload(body)
            prior=db.execute("SELECT payload FROM revision WHERE signal=? AND ordinal=?", (sid,s.revision)).fetchone()
            if prior and prior[0] != payload and _ingest_payload(_read_revision(prior[0])) != payload:
                signal_events.replay(db,sid,s.revision,now(),payload)
                return JSONResponse(status_code=409,content={"detail":"同一来源修订号的内容冲突"})
            if prior:
                signal_events.replay(db,sid,s.revision,now())
                return {"id":sid,"duplicate":True}
            head=db.execute("SELECT max(ordinal) FROM revision WHERE signal=?",(sid,)).fetchone()[0]
            late=head is not None and s.revision<head
            if not late:
                signal_events.verify_work_target(db,work_id,campaign_id,viewer)
            if not saved:
                clarification = str(uuid4()) if not campaign_id else None
                db.execute("INSERT INTO signal VALUES(?,?,?,NULL,NULL,?)",(sid,s.source,s.key,clarification))
                if s.research or (viewer and (work_id or s.causation or s.source=="radar" or not campaign_id and s.source!="batch")):
                    db.execute("INSERT INTO signal_owner VALUES(?,?,?)",(sid,viewer or "",viewer_key[1]))
            db.execute("INSERT INTO revision VALUES(?,?,?,?)",(sid,s.revision,payload,now()))
            if trigger:
                db.execute("INSERT INTO signal_trigger VALUES(?,?,?,?)",(trigger,sid,s.revision,"causal-evidence/v1"))
            if not late and campaign_id and (not saved or not saved["campaign"]):
                register_target(db,sid,campaign_id,work_id)
            return {"id":sid,"duplicate":bool(prior)}

    @router.post("/{sid}/resolve")
    def resolve(sid: UUID,b: Target,request: Request):
        with database() as db:
            found=db.execute("SELECT * FROM signal WHERE id=?",(str(sid),)).fetchone()
            viewer_key=context(active(request))
            if not found or signal_owners(db).get(str(sid),viewer_key)!=viewer_key:
                raise HTTPException(404,"找不到信号")
            _require_current_source(db,str(sid))
            if found["key"].startswith(QUESTION_PREFIX):
                raise HTTPException(409,"读者问题已沿原作品处置，不能在通用入口重定归属")
            cid,wid=target(db,b.campaign,b.work)
            private,_ = _campaign_scope(db,ideas,active(request))
            if cid in private or found["campaign"] in private:
                raise HTTPException(404,"当前账号没有该活动或信号")
            if found["campaign"] and (found["campaign"],found["work"])!=(cid,wid):
                raise HTTPException(409,"信号已确认其他归属")
            signal_events.verify_work_target(db,wid,cid,active(request))
            if wid and viewer_key[0] and not found["campaign"]:
                db.execute("INSERT OR IGNORE INTO signal_owner VALUES(?,?,?)",(str(sid),*viewer_key))
            register_target(db,str(sid),cid,wid)
            return {"id":str(sid)}

    @router.post("/opportunities/{oid}")
    def decide(oid: UUID,d: Decision,request: Request):
        with database() as db:
            private,_ = _campaign_scope(db,ideas,active(request))
            origin=db.execute("SELECT s.campaign,s.id FROM signal s JOIN opportunity o ON o.signal=s.id WHERE o.id=?",
                              (str(oid),)).fetchone()
            viewer_key=context(active(request))
            if origin and (origin[0] in private or signal_owners(db).get(origin[1],viewer_key)!=viewer_key):
                raise HTTPException(404,"当前账号没有该活动的处置权限")
            if not origin:
                raise HTTPException(404,"找不到机会")
            _require_current_source(db,origin[1])
            if (d.accountId is not None and (d.accountId or None) != viewer_key[0] or
                    d.bindingGeneration is not None and d.bindingGeneration != viewer_key[1]):
                raise HTTPException(409, "账号或绑定已变化，请重新核对机会")
            baseline = db.execute("""SELECT brief_version,(SELECT MAX(ordinal) FROM revision WHERE signal=?)
                                   FROM campaign WHERE id=?""",(origin[1],origin[0])).fetchone()
            if (not baseline or d.brief_version is not None and baseline[0]!=d.brief_version or
                    d.signal_version is not None and baseline[1]!=d.signal_version):
                raise HTTPException(409,"简报或来源已更新，请刷新后重新核对")
            if not d.reason.strip():
                raise HTTPException(422, "请填写处置理由")
            latest = db.execute("SELECT COALESCE(MAX(id),0) FROM decision WHERE opportunity=?", (str(oid),)).fetchone()[0]
            if d.expected_revision is not None and d.expected_revision != latest:
                raise HTTPException(409,"处置已更新，请刷新后重新核对")
            if d.state == "merged":
                source, dest = (_merge_scope(db, str(k)) for k in (oid,d.target))
                if not source or source != dest or oid == d.target or merged_inputs(db,str(oid)):
                    raise HTTPException(409, "请选择同一活动、归属和可见范围内的独立机会")
                if _table(db, "allocation_work") and db.execute("SELECT 1 FROM allocation_work WHERE opportunity=?", (str(oid),)).fetchone():
                    raise HTTPException(409, "此机会已有逐号工作，请把其他信号合入本机会")
            elif d.target:
                raise HTTPException(422,"仅合并时指定目标")
            result=db.execute("UPDATE opportunity SET state=? WHERE id=?", (d.state,str(oid)))
            if not result.rowcount:
                raise HTTPException(404,"找不到机会")
            change=db.execute("INSERT INTO decision(opportunity,state,reason,changed) VALUES(?,?,?,?)",
                       (str(oid),d.state,d.reason,now()))
            db.execute("INSERT INTO decision_context VALUES(?,?,?,?,?,?,?,?)",
                       (change.lastrowid,*viewer_key,baseline[1],baseline[0],str(d.target) if d.target else None,
                        d.angle.strip(),d.expected_value.strip()))
            return {"id":str(oid),"state":d.state}

    return router


EXTRA = ("audience", "facts", "deliverables")
BRIEF_FIELDS = ("goal","success","budget_cents","deadline",*EXTRA)


def _table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def _brief(db, campaign):
    fields = {k:campaign[k] if k not in EXTRA else "" for k in BRIEF_FIELDS}
    if _table(db,"brief_snapshot"):
        row = db.execute("SELECT body FROM brief_snapshot WHERE campaign=? AND version=?",
                         (campaign["id"],campaign["brief_version"])).fetchone()
        if row:
            fields.update(json.loads(row[0]))
    return fields


def work_brief(db, work_id):
    row = db.execute("SELECT c.* FROM campaign c JOIN work_ref w ON c.id=w.campaign WHERE w.id=?", (work_id,))
    found = row.fetchone()
    if found is None:
        return None
    campaign = dict(zip((column[0] for column in row.description),found))
    return {"campaign":campaign["id"], "brief_version":campaign["brief_version"], **_brief(db,campaign)}


def save_brief(db, current, changes, reason, viewer, generation, initial=False, *, writer=""):
    db.execute('''CREATE TABLE IF NOT EXISTS brief_snapshot(campaign TEXT REFERENCES campaign,version INTEGER,
        body TEXT,reason TEXT,account TEXT,generation INTEGER,changed TEXT,PRIMARY KEY(campaign,version))''')
    cid, version = current["id"],current["brief_version"]
    before = _brief(db,current)
    after = {**before,**changes}
    if datetime.fromisoformat(before["deadline"]) == datetime.fromisoformat(after["deadline"]):
        after["deadline"] = before["deadline"]
    if not initial:
        if before == after:
            raise HTTPException(409,"简报内容未变化")
        db.execute("INSERT OR IGNORE INTO brief_snapshot VALUES(?,?,?,'原活动简报',NULL,NULL,NULL)",
                   (cid,version,json.dumps(before,ensure_ascii=False)))
        version += 1
        db.execute("UPDATE campaign SET goal=?,success=?,budget_cents=?,deadline=?,brief_version=? WHERE id=?",
                   (after["goal"],after["success"],after["budget_cents"],after["deadline"],version,cid))
    db.execute("INSERT INTO brief_snapshot VALUES(?,?,?,?,?,?,?)",
               (cid,version,json.dumps(after,ensure_ascii=False),reason,viewer,generation,datetime.now(timezone.utc).isoformat()))
    if writer.strip():
        db.execute("""CREATE TABLE IF NOT EXISTS brief_writer(campaign TEXT,version INTEGER,writer TEXT NOT NULL,
                   PRIMARY KEY(campaign,version),FOREIGN KEY(campaign,version) REFERENCES brief_snapshot)""")
        db.execute("INSERT INTO brief_writer VALUES(?,?,?)",(cid,version,writer.strip()))
    return {"id":cid,"brief_version":version}


def _require_current_source(db,sid):
    row = db.execute("SELECT payload FROM revision WHERE signal=? ORDER BY ordinal DESC LIMIT 1",(sid,)).fetchone()
    if row and json.loads(row[0]).get("withdrawn"):
        raise HTTPException(409,"原评论已撤回，不能继续引用")


def _merge_scope(db, oid):
    row = db.execute('''SELECT s.campaign,s.work,s.id FROM signal s JOIN opportunity o ON o.signal=s.id
        WHERE o.id=? AND o.state NOT IN ('closed','skipped','merged') AND s.source!='batch'
        AND s.key NOT LIKE 'feedback-question:%' ''',(oid,)).fetchone()
    return (row[0],row[1],signal_owners(db).get(row[2])) if row else None


def merged_inputs(db, oid):
    if not _table(db,"decision_context"):
        return {}
    return dict(db.execute('''SELECT o.signal,MAX(r.ordinal) FROM decision_context x JOIN decision d ON x.decision=d.id
        JOIN opportunity o ON d.opportunity=o.id JOIN revision r ON r.signal=o.signal
        WHERE x.target=? AND o.state='merged' AND d.id=(SELECT MAX(id) FROM decision WHERE opportunity=o.id)
        GROUP BY o.signal''',(oid,)))


def pending_decisions(directory, ideas, viewer):
    path = directory.root / "signals.sqlite3"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if not _table(db,"signal"):
            return []
        generation = directory.get(viewer)["bindingGeneration"] if viewer else 0
        return _overview(db,directory.root,ideas,viewer,generation)["pending"]


def _overview(db, root, ideas, viewer, generation):
    owned = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='feedback_question' AND type='table'").fetchone():
        owned = {QUESTION_PREFIX+r["id"]:r["account"] for r in db.execute("SELECT id,account FROM feedback_question")}
    private, assigned = _campaign_scope(db, ideas, viewer)
    private_sources = signal_owners(db)
    viewer_key = (viewer, generation)
    shared = {cid for cid, _ in assigned.values()}
    batches = None
    hidden = set()
    signals = []
    for signal in db.execute("SELECT * FROM signal ORDER BY rowid DESC"):
        if signal["source"] == "batch" and batches is None:
            batches = {r["id"] for r in visible_batches(root, viewer)}
        if (private_sources.get(signal["id"], viewer_key) != viewer_key or
                (signal["campaign"] in private and (signal["campaign"],signal["id"]) not in assigned.values()) or
                (signal["source"] == "batch" and signal["key"] not in batches) or
                (signal["key"].startswith(QUESTION_PREFIX) and (not viewer or owned.get(signal["key"]) != viewer))):
            hidden.add(signal["id"])
            continue
        revisions = []
        previous = None
        for r in db.execute("SELECT * FROM revision WHERE signal=? ORDER BY ordinal", (signal["id"],)):
            revisions.append({**_public_revision(r["payload"]), "previous": previous, "received": r["received"]})
            previous = r["ordinal"]
        signals.append({**dict(signal), "revisions": revisions})
    works = "SELECT *, NULL AS account, NULL AS state, NULL AS signal FROM work_ref ORDER BY rowid"
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='allocation_work' AND type='table'").fetchone():
        works = """SELECT r.*, w.account, w.state, o.signal FROM work_ref r
                   LEFT JOIN allocation_work w ON w.id=r.id
                   LEFT JOIN opportunity o ON o.id=w.opportunity ORDER BY r.rowid"""
    visible_works = [dict(x) for x in db.execute(works) if x["signal"] not in hidden
                     and (x["campaign"] not in private or x["id"] in assigned)]
    followups={}
    for signal in signals:
        if signal["work"] and signal["revisions"] and not signal["revisions"][-1].get("withdrawn"):
            followups.setdefault(signal["work"],[]).append({"signal":signal["id"],"revision":signal["revisions"][-1]["revision"],
                "href":"#/ideas/signal/"+signal["id"]})
    for work in visible_works:
        if work["id"] in followups:
            work["followups"]=followups[work["id"]]
    opportunities = []
    history = {}
    contexts = _table(db, "decision_context")
    for row in db.execute("SELECT * FROM decision ORDER BY id"):
        change = dict(row)
        if contexts:
            extra = db.execute("SELECT * FROM decision_context WHERE decision=?", (row["id"],)).fetchone()
            if extra:
                change.update(extra)
        history.setdefault(row["opportunity"], []).append(change)
    for row in db.execute("SELECT * FROM opportunity ORDER BY rowid"):
        if row["signal"] not in hidden:
            opportunities.append({**dict(row), "history":history.get(row["id"],[]),
                                  "members":[sid for sid in merged_inputs(db,row["id"]) if sid not in hidden]})
    owners = dict(db.execute("SELECT campaign,account FROM campaign_owner")) if _table(db,"campaign_owner") else {}
    strategies = content_strategy.origins(db, viewer, generation)
    campaigns = []
    pending = []
    allocated = set()
    allocation_summary = {}
    current_inputs = {}
    versions = {}
    if _table(db, "allocation_decision"):
        for row in db.execute("""SELECT a.opportunity,a.id,a.run,a.inputs,d.detail,d.work,json_extract(d.detail,'$.brief_version') version
                FROM allocation_decision d JOIN allocation a ON a.id=d.allocation ORDER BY a.rowid"""):
            allocated.add(row["opportunity"])
            summary = allocation_summary.get(row["opportunity"])
            if not summary or summary["id"] != row["id"]:
                bounds = json.loads(row["inputs"])
                match = db.execute("SELECT inputs FROM match_run WHERE id=?",(row["run"],)).fetchone()
                if match:
                    current_inputs[row["opportunity"]] = json.loads(match[0])
                summary = {"id":row["id"],"window":bounds["window"], "minutes":bounds["review_minutes"],
                           "platform_cap":bounds["platform_cap"],"frequency":bounds["frequency"],
                           "counts":{},"shortages":{}}
                allocation_summary[row["opportunity"]] = summary
            detail = json.loads(row["detail"])
            counts = summary["counts"]
            counts[detail["state"]] = counts.get(detail["state"],0)+1
            if detail["reason"] in {"剩余预算不足","剩余人工分钟不足","平台额度已满","本号频次已满"}:
                shortages = summary["shortages"]
                shortages[detail["reason"]] = shortages.get(detail["reason"],0)+1
            if row["work"]:
                versions[row["work"]] = row["version"] or 1
    signal_versions = {s["id"]:s["revisions"][-1]["revision"] for s in signals if s["revisions"]}
    for opp in opportunities:
        prior = current_inputs.get(opp["id"])
        opp["requiresRematch"] = bool(prior and (
            prior.get("signal_revision") != signal_versions.get(opp["signal"]) or
            prior.get("members",{}) != {sid:signal_versions.get(sid) for sid in opp["members"]}))
        opp["allocation"] = allocation_summary.get(opp["id"])
    for row in db.execute("SELECT * FROM campaign ORDER BY rowid"):
        cid = row["id"]
        if cid in private and cid not in shared:
            continue
        changes = []
        if _table(db,"brief_snapshot"):
            previous = {}
            writers = dict(db.execute("SELECT version,writer FROM brief_writer WHERE campaign=?",(cid,))) if _table(db,"brief_writer") else {}
            for snap in db.execute("SELECT * FROM brief_snapshot WHERE campaign=? ORDER BY version",(cid,)):
                body = json.loads(snap["body"])
                delta = {k:[previous[k],v] for k,v in body.items() if k in previous and previous[k]!=v}
                changes.append({"version":snap["version"], "reason":snap["reason"], "changed":snap["changed"],
                                "account":snap["account"],"generation":snap["generation"],"delta":delta})
                if snap["version"] in writers:
                    changes[-1]["writer"] = writers[snap["version"]]
                previous = body
        affected = [{"work":w["id"],"version":versions[w["id"]],"signal":w["signal"],"title":w["title"]}
                    for w in visible_works if w["campaign"] == cid and w["id"] in versions and
                    versions[w["id"]] < row["brief_version"] and w["state"] != "adopted"]
        campaigns.append({**dict(row), **_brief(db,row), "changes":changes,"affected":affected,"editable":cid not in private})
        if cid in strategies:
            campaigns[-1]["strategy"] = strategies[cid]
        if affected and cid not in private:
            pending.append({"kind":"brief", "id":cid,"title":row["title"],"revision":row["brief_version"],
                            "reason":f"简报已修订，{len(affected)} 项工作待重新匹配","accountId":owners.get(cid,""),
                            "href":"#/ideas/campaign/"+cid})
    by_signal = {o["signal"]:o for o in opportunities}
    for signal in signals:
        if signal["campaign"] in private or not signal["revisions"]:
            continue
        latest = signal["revisions"][-1]
        if latest.get("withdrawn"):
            continue
        opp = by_signal.get(signal["id"])
        if not opp:
            if signal["campaign"]:
                continue
            reason = "待确认活动归属"
        elif opp["state"] in ("skipped","closed","merged"):
            continue
        elif opp["state"] in ("deferred","awaiting-material"):
            reason = "延后待复核" if opp["state"]=="deferred" else latest.get("gap") or "待补材料"
        elif opp["requiresRematch"]:
            reason = "来源组合或证据已修订，原工作待复评"
        elif opp["id"] in allocated or opp["state"]=="research" and opp["history"]:
            continue
        else:
            reason = "已接受，待组合分配" if opp["state"]=="accepted" else latest.get("gap") or "待判断机会"
        pending.append({"kind":"opportunity" if opp else "attribution","id":opp["id"] if opp else signal["id"],
                        "title":latest.get("evidence") or signal["key"], "reason":reason,
                        "revision":latest["revision"]+len(opp["history"] if opp else []),
                        "accountId":private_sources.get(signal["id"],("",0))[0] or owners.get(signal["campaign"],"")
                            or owned.get(signal["key"],""),
                        "href":"#/ideas/signal/"+signal["id"]})
    return {"campaigns":campaigns,"works":visible_works,"signals":signals,"opportunities":opportunities,"pending":pending}
