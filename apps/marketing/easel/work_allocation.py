"""Transactional allocation of campaign work and shared daily review capacity."""
from collections import Counter
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import sqlite3
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, Field
from . import sku_library
from .marketing_signals import merged_inputs, save_brief
from .candidate_routing import (LOCKED_DECISIONS, effective_disposition, snapshot_assets, unchanged,
                                can_use, visible_assets, visible_decision)
from .operating_accounts_api import selected_account
from .account_packages import AccountPackages

BUSINESS_TIMEZONE=ZoneInfo("Asia/Shanghai")


class Allocate(BaseModel):
    command: UUID
    run: UUID
    previous: int = Field(ge=0)
    window: date
    deadline: AwareDatetime
    budget: int = Field(ge=0,le=10**12)
    unit_cents: int = Field(ge=0,le=10**9)
    production_minutes_each: int | None = Field(default=None, ge=0, le=100000)
    review_minutes: int = Field(ge=0,le=100000)
    minutes_each: int = Field(ge=1,le=100000)
    platform_cap: int = Field(ge=0,le=1000000)
    frequency: int = Field(ge=0,le=10000)
    reason: str = Field(min_length=1,max_length=1000)
    writer: str | None = Field(default=None, max_length=120)
    angles: dict[UUID, str] | None = Field(default=None, max_length=1000)
    priority: list[UUID] = Field(default_factory=list,max_length=1000)


class Result(BaseModel):
    allocation: UUID
    key: UUID
    outcome: Literal["adopt","received"]
    evidence: str = Field(min_length=1,max_length=2000)


def window_expired(day: date, deadline: datetime, now: datetime) -> bool:
    return (day < now.astimezone(BUSINESS_TIMEZONE).date() or deadline <= now
            or deadline.astimezone(BUSINESS_TIMEZONE).date() < day)


@contextmanager
def allocation_ledger(directory, *, preview=False):
    path=directory.root/"signals.sqlite3"
    if not path.is_file():
        raise HTTPException(404,"请先建立活动及候选判断")
    with closing(sqlite3.connect(path,timeout=15)) as db:
        db.row_factory=sqlite3.Row
        db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS allocation(id TEXT PRIMARY KEY, opportunity TEXT REFERENCES opportunity,
            run TEXT REFERENCES match_run, version INTEGER, previous TEXT REFERENCES allocation, campaign TEXT REFERENCES campaign,
            command TEXT UNIQUE, digest TEXT, inputs TEXT, created TEXT, UNIQUE(opportunity,version), UNIQUE(opportunity,digest));
        CREATE TABLE IF NOT EXISTS allocation_writer(allocation TEXT PRIMARY KEY REFERENCES allocation,account TEXT,generation INTEGER);
        CREATE TABLE IF NOT EXISTS allocation_command(id TEXT PRIMARY KEY, allocation TEXT REFERENCES allocation,
            opportunity TEXT, digest TEXT);
        CREATE TABLE IF NOT EXISTS allocation_work(id TEXT PRIMARY KEY REFERENCES work_ref,opportunity TEXT REFERENCES opportunity,
            account TEXT NOT NULL, state TEXT NOT NULL, deadline TEXT NOT NULL, UNIQUE(opportunity,account));
        CREATE TABLE IF NOT EXISTS allocation_gap(id TEXT PRIMARY KEY,work TEXT UNIQUE REFERENCES allocation_work,
            description TEXT, resolved INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS allocation_decision(id TEXT PRIMARY KEY,allocation TEXT REFERENCES allocation,
            account TEXT,work TEXT REFERENCES allocation_work,detail TEXT, UNIQUE(allocation,account));
        CREATE INDEX IF NOT EXISTS allocation_decision_account ON allocation_decision(account);
        CREATE INDEX IF NOT EXISTS allocation_by_match ON allocation(run);
        CREATE TABLE IF NOT EXISTS allocation_reservation(id TEXT PRIMARY KEY,work TEXT UNIQUE REFERENCES allocation_work,
            campaign TEXT REFERENCES campaign,account TEXT,platform TEXT,day TEXT,cents INTEGER,minutes INTEGER);
        CREATE TABLE IF NOT EXISTS allocation_window(day TEXT PRIMARY KEY,minutes INTEGER,platform_cap INTEGER,frequency INTEGER);
        CREATE TABLE IF NOT EXISTS allocation_output(key TEXT PRIMARY KEY,work TEXT REFERENCES allocation_work,
            outcome TEXT,evidence TEXT,received TEXT,status TEXT);
        CREATE TABLE IF NOT EXISTS allocation_brief(campaign TEXT REFERENCES campaign,version INTEGER,budget INTEGER,
            deadline TEXT,reason TEXT,PRIMARY KEY(campaign,version));
        CREATE TABLE IF NOT EXISTS allocation_wake(accepted TEXT, work TEXT REFERENCES allocation_work,
            gap TEXT REFERENCES allocation_gap, asset TEXT, status TEXT, reason TEXT, at TEXT, PRIMARY KEY(accepted,work));
        CREATE TABLE IF NOT EXISTS allocation_wake_fragment(accepted TEXT,work TEXT,version INTEGER,PRIMARY KEY(accepted,work),FOREIGN KEY(accepted,work) REFERENCES allocation_wake);
        CREATE TABLE IF NOT EXISTS allocation_result_version(key TEXT PRIMARY KEY REFERENCES allocation_output,
            allocation TEXT REFERENCES allocation);
        """)
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db
            if preview:
                db.rollback()


def wake_gap(directory, *, work_id, gap_id, asset_id, accepted_id, fragment_version=None):
    """Consume one accepted shot for an existing work; reevaluation owns any later reservation."""
    work, gap, asset, accepted = map(str, (work_id, gap_id, asset_id, accepted_id))
    with allocation_ledger(directory) as db:
        old = db.execute("""SELECT k.*, f.version AS fragment_version FROM allocation_wake k
                           LEFT JOIN allocation_wake_fragment f ON k.work=f.work AND k.accepted=f.accepted
                           WHERE k.accepted=? AND k.work=?""", (accepted, work)).fetchone()
        if old:
            if (old["gap"], old["asset"], old["fragment_version"]) != (gap, asset, fragment_version):
                raise HTTPException(409, "同一验收事件不能改投其他缺口或素材")
            return {**dict(old), "woken": old["status"] == "needs_reevaluation"}
        found = db.execute("""SELECT w.account,w.state,w.deadline,g.resolved FROM allocation_work w
                              JOIN allocation_gap g ON g.work=w.id WHERE w.id=? AND g.id=?""", (work, gap)).fetchone()
        if not found:
            raise HTTPException(404, "未找到该工作的原始缺口")
        now = datetime.now(timezone.utc)
        if found["state"] == "expired" or (found["state"] == "waiting" and datetime.fromisoformat(found["deadline"]) <= now):
            status, reason = "expired", "原工作已过截止，合格素材可另用在新机会"
            db.execute("UPDATE allocation_work SET state='expired' WHERE id=? AND state='waiting'", (work,))
        elif found["state"] != "waiting" or found["resolved"]:
            status, reason = "not_waiting", "原工作没有待处理的这一缺口"
        else:
            with sku_library.connect(directory.root) as material_db:
                try:
                    if fragment_version is None:
                        sku_library.allow(material_db, asset, "production", account=found["account"])
                    elif not any(f["version"] == fragment_version for f in sku_library.fragments(material_db, asset, "production", found["account"])):
                        raise HTTPException(403, "已验收片段不属于当前可用素材版本或已撤回")
                except HTTPException as error:
                    if error.status_code != 403:
                        raise
                    status, reason = "rights_denied", str(error.detail)
                else:
                    db.execute("UPDATE allocation_gap SET resolved=1 WHERE id=?", (gap,))
                    db.execute("UPDATE allocation_work SET state='needs_reevaluation' WHERE id=?", (work,))
                    status, reason = "needs_reevaluation", "合格素材已回传，原工作待重评资源"
        at = now.isoformat()
        db.execute("INSERT INTO allocation_wake VALUES(?,?,?,?,?,?,?)", (accepted, work, gap, asset, status, reason, at))
        if fragment_version is not None:
            db.execute("INSERT INTO allocation_wake_fragment VALUES(?,?,?)", (accepted, work, fragment_version))
        return {"accepted": accepted, "work": work, "gap": gap, "asset": asset, "fragment_version": fragment_version,
                "status": status, "reason": reason,
                "at": at, "woken": status == "needs_reevaluation"}


def capture_requirements(root, campaign):
    """Read the linked shot requirements once, without taking the capture writer lock."""
    path = root / "capture.sqlite3"
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "shot" not in tables:
            return {}
        # A new brief may not yet have any receipts or even a receipt table.
        receipt = ("SELECT shot,asset,fragment FROM capture_receipt WHERE accepted=1"
                   if "capture_receipt" in tables else "SELECT NULL shot,NULL asset,NULL fragment WHERE 0")
        rows = db.execute(f"""
            SELECT json_extract(u.value,'$.workId'),json_extract(u.value,'$.accountId'),r.asset,r.fragment
            FROM shot s JOIN json_each(s.body,'$.beneficiaries') u
            LEFT JOIN ({receipt}) r ON r.shot=s.id
            WHERE json_extract(s.body,'$.campaignId')=? AND json_extract(u.value,'$.workId')!=''
        """, (campaign,))
        required = {}
        for work, account, asset, fragment in rows:
            required.setdefault((work, account), []).append((asset, fragment))
        return required


@contextmanager
def schedule_holds(root):
    """Take calendar then signals in the same order as schedule admission."""
    path = root / "publication-calendar" / "calendar.sqlite3"
    holds = Counter()
    if not path.exists():
        yield holds
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=15)) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='entry'").fetchone():
            for work, state, fee in db.execute("SELECT work,state,fee FROM entry"):
                if state in {"withdrawn", "superseded", "missed", "not_sent"}:
                    continue
                if fee or state in {"scheduled", "paused", "awaiting_handoff", "dispatching", "unknown", "record_pending"}:
                    holds[work] += max(0, fee)
        yield holds


def committed_work(db, campaign, scheduled):
    """Count a work's existing reservation once, even across retries and multiple runs."""
    obligations = Counter()
    reservations = {r["work"]: r for r in db.execute(
        "SELECT work,id,cents FROM allocation_reservation WHERE campaign=?", (campaign,)
    )}
    for work, in db.execute("SELECT id FROM work_ref WHERE campaign=?", (campaign,)):
        if work in scheduled:
            obligations[work] = scheduled[work]
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_run'").fetchone():
        for row in db.execute("""
                SELECT r.work,r.state run_state,r.budget,r.reservation,q.id,q.state,q.fee_status,q.fee_cents
                FROM work_run r JOIN work_ref w ON w.id=r.work
                LEFT JOIN work_run_attempt a ON a.run=r.id
                LEFT JOIN work_run_request q ON q.attempt=a.id
                WHERE w.campaign=?""", (campaign,)):
            cents = max(0, row["fee_cents"] or 0)
            unresolved = row["id"] and (
                row["state"] not in {"completed", "failed", "stopped"}
                or row["fee_status"] in {"unknown", "pending", "unreported"}
                or (row["fee_cents"] is None and row["fee_status"] not in {"not_submitted", "no_charge", "local", "simulated"})
            )
            if row["run_state"] not in {"completed","superseded"} or unresolved:
                original = reservations.get(row["work"])
                if (not original or row["reservation"] != original["id"]
                        or (row["budget"] or 0) > original["cents"]):
                    raise HTTPException(409, "在途工作或未核账请求的原预留不完整，请核对原工作预算")
            if row["run_state"] not in {"completed","superseded"} or unresolved or cents:
                obligations[row["work"]] += cents
    if any(work not in reservations or reservations[work]["cents"] < fee for work, fee in obligations.items()):
        raise HTTPException(409, "原工作预留缺失或低于已发生费用，请核查原请求及排期后再分配")
    return obligations.keys()


def work_costs(db, oid, viewer, generation):
    """Live production costs by work. Never conflate reservations with paid invoices."""
    ledger = {}
    if not viewer:
        return ledger
    has_requests = db.execute("SELECT 1 FROM sqlite_master WHERE name='work_run_request'").fetchone()
    for row in db.execute("""SELECT w.id,r.cents,r.minutes,r.day FROM allocation_work w
            LEFT JOIN allocation_reservation r ON r.work=w.id WHERE w.opportunity=? AND w.account=?""", (oid,viewer)):
        latest = db.execute("""SELECT json_extract(detail,'$.bindingGeneration') FROM allocation_decision
                               WHERE work=? ORDER BY rowid DESC LIMIT 1""",(row["id"],)).fetchone()
        if not latest or (latest[0] or 0) != generation:
            continue
        entry = dict(row)
        if has_requests:
            entry.update(db.execute("""SELECT COUNT(*) requests, COALESCE(SUM(q.fee_cents),0) actual,
                    COUNT(CASE WHEN q.fee_status IN ('pending','unknown','unreported') OR
                        (q.fee_cents IS NULL AND q.fee_status NOT IN ('local','not_submitted','no_charge','simulated'))
                        THEN 1 END) unresolved
                FROM work_run r JOIN work_run_attempt a ON a.run=r.id JOIN work_run_request q ON q.attempt=a.id
                WHERE r.work=? AND r.account=?""", (row["id"],viewer)).fetchone())
        ledger[row["id"]] = entry
    return ledger


def routes(directory):
    router=APIRouter(prefix="/api/marketing-signals/opportunities")

    def read(db,aid,viewer):
        row=db.execute("SELECT * FROM allocation WHERE id=?",(aid,)).fetchone()
        wakes = [dict(x) for x in db.execute("""SELECT k.*,w.state currentState FROM allocation_wake k
                 JOIN allocation_work w ON k.work=w.id WHERE w.opportunity=? ORDER BY k.rowid""",(row["opportunity"],))]
        visible = visible_assets(directory.root, [w["asset"] for w in wakes], viewer)
        for wake in wakes:
            if wake["asset"] not in visible:
                wake.pop("asset")
        brief=db.execute("SELECT brief_version,deadline,budget_cents FROM campaign WHERE id=?",(row["campaign"],)).fetchone()
        origin = db.execute("SELECT account,generation FROM allocation_writer WHERE allocation=?", (aid,)).fetchone()
        return {**dict(row),"inputs":json.loads(row["inputs"]), "wakes":wakes, "origin":dict(origin) if origin else None,
                "workCosts":work_costs(db,row["opportunity"],viewer,directory.get(viewer)["bindingGeneration"] if viewer else 0),"brief":dict(brief),
                "decisions":[visible_decision(json.loads(x[0]),viewer) for x in db.execute("SELECT detail FROM allocation_decision WHERE allocation=? ORDER BY rowid",(aid,))],
                "results":[dict(x) for x in db.execute("""SELECT o.key,o.work,o.outcome,o.received,o.status,v.allocation,
                CASE WHEN w.account=? THEN o.evidence ELSE '切换至本号查看凭据' END evidence
                FROM allocation_output o LEFT JOIN allocation_result_version v ON v.key=o.key JOIN allocation_work w ON w.id=o.work
                WHERE w.opportunity=? ORDER BY o.rowid""",(viewer,row["opportunity"]))]}

    @router.get("/{oid}/allocations")
    def history(oid:UUID,request:Request):
        viewer = selected_account(directory, request)
        with allocation_ledger(directory) as db:
            return [read(db,x[0],viewer) for x in db.execute("SELECT id FROM allocation WHERE opportunity=? ORDER BY version DESC",(str(oid),))]

    @router.post("/{oid}/allocations")
    def allocate(oid:UUID,cmd:Allocate,request:Request):
        return evaluate(oid,cmd,request,preview=False)

    @router.post("/{oid}/allocations/preview")
    def preview_allocation(oid:UUID,cmd:Allocate,request:Request):
        # Run the same admission checks and roll back the entire business transaction.
        # Never expose transient IDs as receipts for work that was not reserved.
        proposal = evaluate(oid,cmd,request,preview=True)
        keys = ("account", "name", "state", "reason", "carried_from")
        return {"inputs": proposal["inputs"], "run": proposal["run"],
                "decisions": [{key: decision[key] for key in keys if key in decision}
                              for decision in proposal["decisions"]]}

    def evaluate(oid:UUID,cmd:Allocate,request:Request,*,preview:bool):
        viewer = selected_account(directory, request)
        oid=str(oid)
        run=str(cmd.run)
        payload=cmd.model_dump(mode="json",exclude={"command"}, exclude_none=True)
        digest=sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
        with schedule_holds(directory.root) as scheduled, allocation_ledger(directory, preview=preview) as db:
            key=str(cmd.command)
            alias=db.execute("SELECT * FROM allocation_command WHERE id=?",(key,)).fetchone()
            if alias:
                if alias["digest"]!=digest or alias["opportunity"]!=oid:
                    raise HTTPException(409,"分配命令已用于不同内容")
                return read(db,alias["allocation"],viewer)
            prev_cmd=db.execute("SELECT * FROM allocation WHERE command=?",(key,)).fetchone()
            if prev_cmd and (prev_cmd["opportunity"]!=oid or prev_cmd["digest"]!=digest):
                raise HTTPException(409,"分配命令已用于不同内容")
            replay=prev_cmd or db.execute("SELECT * FROM allocation WHERE opportunity=? AND digest=?",(oid,digest)).fetchone()
            if replay:
                db.execute("INSERT INTO allocation_command VALUES(?,?,?,?)",(key,replay["id"],oid,digest))
                return read(db,replay["id"],viewer)
            match=db.execute("""SELECT r.inputs,r.created,r.strategy,o.state FROM match_run r JOIN opportunity o ON o.id=r.opportunity
                WHERE r.id=? AND r.opportunity=?""",(run,oid)).fetchone()
            if not match or match["state"] in {"closed","merged","deferred","skipped"}:
                raise HTTPException(409,"原机会已结束或候选版本无效")
            match_inputs=json.loads(match["inputs"])
            campaign=match_inputs["campaign"]
            revision=db.execute("SELECT COALESCE(MAX(id),0) FROM decision WHERE opportunity=?",(oid,)).fetchone()[0]
            if match_inputs.get("decisionRevision",0)!=revision:
                raise HTTPException(409,"机会处置已变化，请重新核对候选")
            current_signal=db.execute("SELECT MAX(ordinal) FROM revision WHERE signal=?",(match_inputs["signal"],)).fetchone()[0]
            if current_signal!=match_inputs["signal_revision"] or merged_inputs(db,oid)!=match_inputs.get("members",{}):
                raise HTTPException(409,"信号已修订，请重新匹配候选")
            current_assets={a["id"]:a for a in snapshot_assets(directory.root,[a["id"] for a in match_inputs["assets"]])}
            if any(not unchanged(current_assets[a["id"]],a) for a in match_inputs["assets"]):
                raise HTTPException(409,"素材版本或权利已改变，请重新匹配候选")
            now=datetime.now(timezone.utc)
            day=cmd.window.isoformat()
            deadline=cmd.deadline.astimezone(timezone.utc)
            prev=db.execute("SELECT * FROM allocation WHERE opportunity=? ORDER BY version DESC LIMIT 1",(oid,)).fetchone()
            if cmd.previous!=(prev["version"] if prev else 0):
                raise HTTPException(409,"分配版本冲突，请刷新后重评")
            original=db.execute("SELECT * FROM campaign WHERE id=?",(campaign,)).fetchone()
            brief_version=original["brief_version"]
            if brief_version!=match_inputs.get("brief_version",1):
                own_update=prev and prev["run"]==run and db.execute(
                    "SELECT 1 FROM allocation_decision WHERE allocation=? AND json_extract(detail,'$.brief_version')=?",
                    (prev["id"],brief_version)).fetchone()
                if not own_update:
                    raise HTTPException(409,"活动简报已变化，请按最新版本重新匹配")
            if not prev and (cmd.budget>original["budget_cents"] or deadline>datetime.fromisoformat(original["deadline"])):
                raise HTTPException(409,"首次分配不得超过原活动预算及截止")
            if prev and (cmd.budget!=original["budget_cents"] or deadline!=datetime.fromisoformat(original["deadline"])):
                db.execute("INSERT OR IGNORE INTO allocation_brief VALUES(?,?,?,?,?)",
                           (campaign,original["brief_version"],original["budget_cents"],original["deadline"],"原活动简报"))
                save_brief(db, original, {"budget_cents":cmd.budget,"deadline":deadline.isoformat()},cmd.reason,
                           viewer,directory.get(viewer)["bindingGeneration"] if viewer else 0,writer=cmd.writer or "")
                brief_version+=1
                db.execute("INSERT INTO allocation_brief VALUES(?,?,?,?,?)",
                           (campaign,original["brief_version"]+1,cmd.budget,deadline.isoformat(),cmd.reason))
            # Re-evaluate this opportunity's unadopted reservations; other commitments remain occupied.
            prior_reservations={x["work"]:dict(x) for x in db.execute("""SELECT r.* FROM allocation_reservation r JOIN allocation_work w ON w.id=r.work
                    WHERE w.opportunity=? AND w.state!='adopted'""",(oid,))}
            out_of_scope={x["account"] for x in db.execute("SELECT account FROM match_result WHERE run=? AND json_extract(decision,'$.status')='out_of_scope'",(run,))}
            committed = committed_work(db, campaign, scheduled)
            db.executemany("DELETE FROM allocation_reservation WHERE work=?",[
                (k,) for k,v in prior_reservations.items() if v["account"] not in out_of_scope and k not in committed
            ])
            others=list(db.execute("SELECT * FROM allocation_reservation WHERE day=?",(day,)))
            spent=db.execute("SELECT COALESCE(sum(cents),0) FROM allocation_reservation WHERE campaign=?",(campaign,)).fetchone()[0]
            minutes=sum(r["minutes"] for r in others)
            quotas=Counter(r["platform"] for r in others)
            counts=Counter(r["account"] for r in others)
            if spent>cmd.budget or minutes>cmd.review_minutes or any(n>cmd.platform_cap for n in quotas.values()) or any(n>cmd.frequency for n in counts.values()):
                raise HTTPException(409,"调整后的容量无法覆盖已有承诺")
            old_limits=db.execute("SELECT * FROM allocation_window WHERE day=?",(day,)).fetchone()
            shared_window=db.execute("""SELECT 1 FROM allocation_reservation r JOIN allocation_work w ON r.work=w.id
                                     WHERE r.day=? AND w.opportunity<>? LIMIT 1""",(day,oid)).fetchone()
            if old_limits and (not prev or shared_window) and (old_limits["minutes"],old_limits["platform_cap"],old_limits["frequency"])!=(cmd.review_minutes,cmd.platform_cap,cmd.frequency):
                raise HTTPException(409,"本窗口已有容量合同，请沿用已冻结的额度")
            db.execute("INSERT OR REPLACE INTO allocation_window VALUES(?,?,?,?)",(day,cmd.review_minutes,cmd.platform_cap,cmd.frequency))
            with AccountPackages(directory).db() as packages:
                effective={a["id"]:a for a in packages.execute("SELECT a.id,a.generation,COALESCE(h.active,0) active FROM account a LEFT JOIN package_head h ON a.id=h.account")}
            rows=[]
            for x in db.execute("SELECT * FROM match_result WHERE run=? ORDER BY rowid",(run,)):
                decision=json.loads(x["decision"])
                active=effective.get(x["account"])
                if decision["status"]!="out_of_scope" and (not active or active["active"]!=decision["package_version"]):
                    raise HTTPException(409,"账号包生效版本已变化，请重新匹配候选")
                if decision["status"]!="out_of_scope" and active["generation"]!=decision.get("bindingGeneration",0):
                    raise HTTPException(409,"候选账号绑定已变化，请重新匹配")
                override=db.execute("SELECT disposition,reason,revision FROM match_change WHERE run=? AND account=? ORDER BY revision DESC LIMIT 1",(run,x["account"])).fetchone()
                decision["correctionRevision"]=override["revision"] if override else 0
                decision["effective"]=effective_disposition(decision["status"], override)
                if decision["effective"]=="eligible" and not any(can_use(a,x["account"]) for a in current_assets.values()):
                    raise HTTPException(409,"此账号缺少可制作素材授权，请重新匹配")
                if override and decision["status"] not in LOCKED_DECISIONS:
                    decision["reason"]=override["reason"]
                rows.append(decision)
            previous_works=list(db.execute("SELECT * FROM allocation_work WHERE opportunity=?",(oid,)))
            gap_works = {x[0] for x in db.execute("""SELECT g.work FROM allocation_gap g
                         JOIN allocation_work w ON w.id=g.work WHERE w.opportunity=?""", (oid,))}
            shots = capture_requirements(directory.root, campaign) if gap_works else {}
            if any(w["account"] not in {r["account"] for r in rows} for w in previous_works):
                raise HTTPException(409,"候选版本遗漏历史工作，请重评完整范围")
            angles = payload.get("angles", {})
            if not set(angles) <= {r["account"] for r in rows} - out_of_scope or any(
                    not v.strip() or len(v)>300 for v in angles.values()):
                raise HTTPException(422,"请为本轮候选填写有效角度，每号最多 300 字")
            priority=list(dict.fromkeys(map(str,cmd.priority)))
            if not set(priority)<={r["account"] for r in rows}:
                raise HTTPException(422,"人工排序包含其他机会的账号")
            ordered={a:i for i,a in enumerate(priority)}
            rows.sort(key=lambda r:(ordered.get(r["account"],len(priority)),-r["score"],r["account"]))
            aid=str(uuid4())
            db.execute("INSERT INTO allocation VALUES(?,?,?,?,?,?,?,?,?,?)",(aid,oid,run,cmd.previous+1,prev["id"] if prev else None,
                       campaign,str(cmd.command),digest,json.dumps(payload,ensure_ascii=False),now.isoformat()))
            db.execute("INSERT INTO allocation_command VALUES(?,?,?,?)",(key,aid,oid,digest))
            db.execute("INSERT INTO allocation_writer VALUES(?,?,?)",
                       (aid,viewer,directory.get(viewer)["bindingGeneration"] if viewer else 0))
            for r in rows:
                account=r["account"]
                platform=r["platform"]
                existing=db.execute("SELECT * FROM allocation_work WHERE opportunity=? AND account=?",(oid,account)).fetchone()
                work_id=existing["id"] if existing else None
                required = shots.get((work_id, account), []) if work_id in gap_works else []
                held = prior_reservations.get(work_id) if work_id in committed else None
                same_window = held and held["day"] == day
                extra_cost = max(0, cmd.unit_cents - (held["cents"] if held else 0))
                extra_minutes = max(0, cmd.minutes_each - (held["minutes"] if same_window else 0))
                reservation=held["id"] if held else None
                gap=None
                reason=""
                if account in out_of_scope and prev:
                    old=db.execute("SELECT detail FROM allocation_decision WHERE allocation=? AND account=?",(prev["id"],account)).fetchone()
                    if old:
                        detail=json.loads(old[0])
                        detail["id"]=str(uuid4())
                        detail["carried_from"]=prev["id"]
                        db.execute("INSERT INTO allocation_decision VALUES(?,?,?,?,?)",(detail["id"],aid,account,work_id,json.dumps(detail,ensure_ascii=False)))
                        continue
                if existing and existing["state"]=="adopted":
                    state="adopted"
                    reason="原分配结果已采用，保留预留和证据"
                    reservation=db.execute("SELECT id FROM allocation_reservation WHERE work=?",(work_id,)).fetchone()[0]
                elif window_expired(cmd.window,deadline,now):
                    state="expired"
                    reason="窗口已过或晚于活动截止"
                elif r["status"] in LOCKED_DECISIONS:
                    state="deferred"
                    reason=r["reason"]
                elif required and any(asset is None for asset, _ in required):
                    state="waiting"
                    reason="原工作仍有镜头待验收，请在拍摄单补齐合格回传"
                elif existing and existing["state"]=="needs_reevaluation" and db.execute(
                    "SELECT 1 FROM allocation_wake WHERE work=? AND status='needs_reevaluation' AND at>=? LIMIT 1",
                    (work_id,match["created"])).fetchone():
                    state="needs_reevaluation"
                    reason="镜头验收发生在本次匹配之后，请用回传素材重新匹配"
                elif required and any(
                    not any(ref["id"] == asset and fragment in ref["fragments"] for ref in r.get("asset_refs", []))
                    for asset, fragment in required
                ):
                    state="needs_reevaluation"
                    reason="请用本工作已验收的素材片段重新匹配，并核实制作权限"
                elif r["effective"]=="missing_material":
                    state="waiting"
                    reason=r["reason"]
                elif r["effective"]!="eligible" and not (r["effective"]=="deferred_budget" and r["status"]=="deferred_budget" and cmd.budget>0):
                    state="deferred"
                    reason=r["reason"]
                elif cmd.budget==0 or spent+extra_cost>cmd.budget:
                    state="deferred"
                    reason="剩余预算不足"
                elif minutes+extra_minutes>cmd.review_minutes:
                    state="deferred"
                    reason="剩余人工分钟不足"
                elif not same_window and quotas[platform]>=cmd.platform_cap:
                    state="deferred"
                    reason="平台额度已满"
                elif not same_window and counts[account]>=cmd.frequency:
                    state="deferred"
                    reason="本号频次已满"
                else:
                    state="ready"
                    reason="预算、时窗、额度、频次与审核容量均可用"
                if state in {"waiting","ready"} and not work_id:
                    work_id=str(uuid4())
                    db.execute("INSERT INTO work_ref VALUES(?,?,?)",(work_id,campaign,original["title"]+" · "+r["name"]))
                    db.execute("INSERT INTO allocation_work VALUES(?,?,?,?,?)",(work_id,oid,account,state,deadline.isoformat()))
                elif work_id and state!="adopted":
                    db.execute("UPDATE allocation_work SET state=?,deadline=? WHERE id=?",(state,deadline.isoformat(),work_id))
                if state=="waiting":
                    db.execute("""INSERT INTO allocation_gap VALUES(?,?,?,0) ON CONFLICT(work) DO UPDATE SET
                                  description=excluded.description,resolved=0""",(str(uuid4()),work_id,reason))
                    gap=db.execute("SELECT id FROM allocation_gap WHERE work=?",(work_id,)).fetchone()[0]
                elif state=="ready":
                    db.execute("UPDATE allocation_gap SET resolved=1 WHERE work=?",(work_id,))
                    reservation=prior_reservations.get(work_id,{}).get("id",str(uuid4()))
                    if held:
                        db.execute("UPDATE allocation_reservation SET day=?,cents=cents+?,minutes=? WHERE id=?",
                                   (day, extra_cost, (held["minutes"] if same_window else 0)+extra_minutes, reservation))
                    else:
                        db.execute("INSERT INTO allocation_reservation VALUES(?,?,?,?,?,?,?,?)",
                                   (reservation,work_id,campaign,account,platform,day,cmd.unit_cents,cmd.minutes_each))
                    spent+=extra_cost
                    minutes+=extra_minutes
                    if not same_window:
                        quotas[platform]+=1
                        counts[account]+=1
                prior=db.execute("""SELECT json_extract(a.inputs,'$.window') window,
                        MAX(CASE WHEN json_extract(d.detail,'$.state') IN ('ready','adopted') THEN 1 ELSE 0 END) chosen
                    FROM allocation_decision d JOIN allocation a ON a.id=d.allocation
                    WHERE d.account=? AND json_extract(a.inputs,'$.window')<? GROUP BY window ORDER BY window DESC""",(account,day))
                consecutive=0
                for d in prior:
                    if d["chosen"]:
                        break
                    consecutive+=1
                did=str(uuid4())
                item={"id":did,"brief_version":brief_version,"bindingGeneration":r.get("bindingGeneration",0),
                    "packageVersion":r["package_version"],"correctionRevision":r["correctionRevision"],
                    "signalRevision":current_signal,"decisionRevision":revision,"matchingStrategy":match["strategy"],"simulation":bool(match_inputs.get("simulation")),
                    "matchRun":run,"members":match_inputs.get("members",{}),"account":account,"name":r["name"],"platform":platform,"work":work_id,
                    "gap":gap,"reservation":reservation,"state":state,"reason":reason,"cold_start":r["cold_start"],
                    "unselected_windows":consecutive+1 if state not in {"ready","adopted"} else 0,
                    "next_review":{"needs_reevaluation":"用已验收素材重评资源后","waiting":"补充合格素材后","deferred":"预算、审核余量或新窗口变化时","expired":"负责人确认新截止后"}.get(state,"结果到达时")}
                if account in angles:
                    item["angle"] = angles[account].strip()
                if prev and existing and (state=="adopted" or held):
                    before = db.execute("SELECT detail FROM allocation_decision WHERE allocation=? AND account=?",
                                        (prev["id"],account)).fetchone()
                    original_angle = json.loads(before[0]).get("angle") if before else None
                    if item.get("angle") and original_angle != item["angle"]:
                        raise HTTPException(409,"已有制作承诺，请保留本号原角度或另开机会")
                    if original_angle:
                        item["angle"] = original_angle
                if work_id and not held and state in {"waiting","ready"}:
                    title = original["title"] + " · " + r["name"]
                    if item.get("angle"):
                        title += " · " + item["angle"]
                    db.execute("UPDATE work_ref SET title=? WHERE id=?", (title,work_id))
                if held:
                    item["retained_cents"] = held["cents"]
                db.execute("INSERT INTO allocation_decision VALUES(?,?,?,?,?)",(did,aid,account,work_id,json.dumps(item,ensure_ascii=False)))
            return read(db,aid,viewer)

    @router.post("/{oid}/works/{wid}/result")
    def result(oid:UUID,wid:UUID,b:Result,request:Request):
        viewer = selected_account(directory, request)
        with allocation_ledger(directory) as db:
            work=db.execute("SELECT * FROM allocation_work WHERE id=? AND opportunity=?",(str(wid),str(oid))).fetchone()
            if not work:
                raise HTTPException(404,"原工作不存在")
            if viewer!=work["account"]:
                raise HTTPException(403,"请先切换至工作所属账号登记或查回结果")
            allocation=str(b.allocation)
            belongs=db.execute("""SELECT a.version,d.detail FROM allocation_decision d JOIN allocation a ON a.id=d.allocation
                       WHERE a.id=? AND d.work=? AND a.opportunity=?""",(allocation,str(wid),str(oid))).fetchone()
            if not belongs:
                raise HTTPException(409,"结果与原分配版本不匹配")
            existing=db.execute("SELECT o.*,v.allocation FROM allocation_output o LEFT JOIN allocation_result_version v ON v.key=o.key WHERE o.key=?",(str(b.key),)).fetchone()
            if existing:
                if (existing["work"],existing["outcome"],existing["evidence"],existing["allocation"])!=(str(wid),b.outcome,b.evidence,allocation):
                    raise HTTPException(409,"结果键内容冲突")
                return dict(existing)
            now=datetime.now(timezone.utc)
            latest=db.execute("SELECT MAX(version) FROM allocation WHERE opportunity=?",(str(oid),)).fetchone()[0]
            later=db.execute("""SELECT d.detail FROM allocation_decision d JOIN allocation a ON a.id=d.allocation
                   WHERE a.opportunity=? AND d.work=? AND a.version>? ORDER BY a.version""",
                   (str(oid),str(wid),belongs["version"])).fetchall()
            superseded = (latest!=belongs["version"] and
                          (len(later)!=latest-belongs["version"] or any(not json.loads(r[0]).get("carried_from") for r in later)))
            frozen=json.loads(belongs["detail"])
            binding_changed=directory.get(viewer)["bindingGeneration"]!=frozen.get("bindingGeneration",0)
            if superseded or binding_changed:
                status="late"
            elif work["state"]=="expired" or datetime.fromisoformat(work["deadline"])<=now:
                status="late"
                db.execute("UPDATE allocation_work SET state='expired' WHERE id=? AND state!='adopted'",(str(wid),))
            elif b.outcome=="adopt":
                active=db.execute("""SELECT o.signal,o.state,c.brief_version,MAX(r.ordinal) ordinal
                 FROM opportunity o JOIN signal s ON s.id=o.signal JOIN campaign c ON c.id=s.campaign
                 JOIN revision r ON r.signal=o.signal WHERE o.id=? GROUP BY o.id""",(str(oid),)).fetchone()
                if (not active or active["state"] in {"closed","merged","skipped","deferred"}
                        or active["brief_version"]!=frozen.get("brief_version",1)
                        or active["ordinal"]!=frozen.get("signalRevision",active["ordinal"])
                        or merged_inputs(db,str(oid))!=frozen.get("members",{})):
                    raise HTTPException(409,"机会证据或简报已变化，请重新分配后核对采用")
                if frozen.get("matchRun"):
                    correction=db.execute("SELECT COALESCE(MAX(revision),0) FROM match_change WHERE run=? AND account=?",
                        (frozen["matchRun"],viewer)).fetchone()[0]
                    if correction!=frozen["correctionRevision"]:
                        raise HTTPException(409,"候选结论已更正，请重新分配后核对采用")
                if work["state"]!="ready":
                    raise HTTPException(409,"仅获准工作可登记采用")
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='work_generation_contract'").fetchone():
                    from .creative_versions import CreativeStore
                    from . import work_generation

                    run = db.execute("SELECT * FROM work_run WHERE work=? ORDER BY rowid DESC LIMIT 1",
                                     (str(wid),)).fetchone()
                    if run and work_generation.snapshot(db, run):
                        if viewer != work["account"] or run["account"] != viewer:
                            raise HTTPException(403, "请切换至工作所属账号核对采用")
                        if run["state"] != "completed" or not db.execute(
                                "SELECT 1 FROM sqlite_master WHERE name='creative_version'").fetchone():
                            raise HTTPException(409, "请先完成本次执行、组版和交稿检查")
                        store = CreativeStore(directory)
                        version = store.head(db, str(wid))
                        if not version:
                            raise HTTPException(409, "请先完成本次执行的组版和交稿检查")
                        if b.evidence!=version:
                            raise HTTPException(409,"采用凭据须为本次执行的当前作品版本")
                        row = store.row(db, version)
                        if row["account"] != viewer or row["run"] != run["id"]:
                            raise HTTPException(409, "当前作品未采用本次执行结果，请重新组版")
                        body = json.loads(row["body"])
                        store.valid(viewer, body)
                        work_generation.require_passed(work_generation.review_creative(store, db, row, body))
                source=db.execute("""SELECT r.inputs,d.decision FROM allocation a JOIN match_run r ON a.run=r.id
                          JOIN match_result d ON d.run=r.id WHERE a.id=? AND d.account=?""",(allocation,work["account"])).fetchone()
                pinned=json.loads(source["inputs"])["assets"]
                required={a["id"]:a for a in pinned if can_use(a,work["account"])}
                decision=json.loads(source["decision"])
                if "asset_refs" in decision:
                    required={r["id"]:required[r["id"]] for r in decision["asset_refs"] if r["id"] in required}
                applicable=snapshot_assets(directory.root,list(required))
                if not applicable or any(not can_use(a,work["account"]) or not unchanged(a,required[a["id"]]) for a in applicable):
                    raise HTTPException(409,"原工作素材或片段现已不可用于本号，采用被拒绝")
                status="adopted"
                db.execute("UPDATE allocation_work SET state='adopted' WHERE id=?",(str(wid),))
            else:
                status="received"
            db.execute("INSERT INTO allocation_output VALUES(?,?,?,?,?,?)",(str(b.key),str(wid),b.outcome,b.evidence,now.isoformat(),status))
            db.execute("INSERT INTO allocation_result_version VALUES(?,?)",(str(b.key),allocation))
            return {**dict(db.execute("SELECT * FROM allocation_output WHERE key=?",(str(b.key),)).fetchone()),"allocation":allocation}
    return router
