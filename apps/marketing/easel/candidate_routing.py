"""Bounded account recall against a pinned opportunity and local material grants."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import sqlite3
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from .account_packages import AccountPackages, EMPTY
from . import sku_library
from .marketing_signals import merged_inputs, _brief
from .operating_accounts_api import selected_account

STRATEGY = "account-evidence-recall/v2"
LOCKED_DECISIONS = {"hard_excluded", "out_of_scope"}


def effective_disposition(status, correction):
    # Preserve older corrections for audit without turning an excluded account into work.
    return status if status in LOCKED_DECISIONS or not correction else correction["disposition"]


def visible_assets(root, ids, viewer):
    path = root / "sku-library.sqlite3"
    if not ids or not path.is_file():
        return set()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        visible = set()
        for aid in set(ids):
            try:
                sku_library.allow(db, aid, "research", viewer, whole=False)
            except HTTPException as error:
                if error.status_code not in (403, 404):
                    raise
            else:
                visible.add(aid)
        return visible


def visible_decision(decision, viewer):
    """Older decisions can contain verbatim package clauses and operator notes."""
    if viewer and decision.get("account") == viewer:
        return decision
    if decision.get("state") in {"waiting", "deferred"}:
        reason = decision.get("reason")
        public = {
            "剩余预算不足", "剩余人工分钟不足", "平台额度已满", "本号频次已满",
            "命中账号禁区", "命中已登记反例", "输入素材没有本 SKU 可用于制作的权利",
            "已召回；本轮深评名额已满", "本次复评仅覆盖选定账号",
            "原工作仍有镜头待验收，请在拍摄单补齐合格回传",
        }
        if reason not in public:
            return {**decision, "reason": "缺少可制作素材" if decision["state"] == "waiting" else "请切换至本号核对延期依据"}
    return decision


class MatchRequest(BaseModel):
    topic: str = Field(max_length=500)
    sku: str = Field(max_length=150)
    audience: str = Field(max_length=500)
    assets: list[UUID] = Field(max_length=100)
    k: int = Field(ge=0, le=1000)
    budget_cents: int = Field(ge=0)
    focus: list[UUID] = Field(default_factory=list, max_length=1000)
    expand: list[UUID] = Field(default_factory=list, max_length=1000)


class Correct(BaseModel):
    expected: int = Field(ge=0)
    disposition: Literal["eligible","missing_material","unsuitable","deferred_budget"]
    reason: str = Field(min_length=1,max_length=1000)


def terms(text):
    terms = set()
    for token in re.findall(r"[a-z0-9][a-z0-9_.-]*|[\u3400-\u9fff]+", text.lower()):
        terms.add(token)
        if re.fullmatch(r"[\u3400-\u9fff]+", token):
            terms.update(token[i:i+2] for i in range(len(token)-1))
    return terms


def phrases(value):
    return [v.strip() for v in re.split(r"[\n；;,，]", value) if v.strip()]


def snapshot_assets(root, ids, *, viewer=None, check_viewer=False):
    """Use the material owner's effective ACL and fragment versions for one batch."""
    if not ids:
        return []
    if not (root / "sku-library.sqlite3").is_file():
        raise HTTPException(404, "素材库尚无原件")
    result = []
    with sku_library.connect(root) as db:
        for asset_id in dict.fromkeys(map(str, ids)):
            acl = (sku_library.permitted(db, asset_id, viewer) if check_viewer
                   else sku_library.access_snapshot(db, asset_id))
            readers = acl["readers"] if acl["visibility"] == "accounts" else None
            representative = readers[0] if readers else None
            asset = sku_library.current(db, asset_id)
            try:
                sku_library.allow(db, asset_id, "production", representative, whole=False)
                fragments = sku_library.fragments(db, asset_id, "production", representative)
                try:
                    sku_library.allow(db, asset_id, "production", representative)
                    whole = True
                except HTTPException as error:
                    if error.status_code != 403:
                        raise
                    whole = False
            except HTTPException as error:
                if error.status_code != 403:
                    raise
                fragments, whole = [], False
            allowed = whole or bool(fragments)
            description = " ".join(([asset["source"]] if whole else []) + [f["text"] for f in fragments])
            result.append({"id": asset_id, "sku": asset["sku"], "version": asset["version"], "variant": asset["variant"],
                           "fact_version": asset["fact_version"], "digest": asset["digest"], "allowed": allowed,
                           "description": description, "annotation_count": len(fragments), "whole": whole,
                           "fragments": [f["version"] for f in fragments], "readers": readers,
                           "evidence_digest": sha256(description.encode()).hexdigest()})
    return result


def can_use(asset, account):
    readers = asset.get("readers")
    return asset["allowed"] and (readers is None or account in readers)


def pin_asset(asset):
    # Portfolio snapshots expose the version and digest; restricted annotation text stays in its owner's library.
    return {**asset, "description": ""} if asset["readers"] is not None else asset


def unchanged(current, pinned):
    snapshot = pin_asset(current)
    if "readers" in pinned:
        return snapshot == pinned
    # Older snapshots were created when all production grants were workspace-wide.
    return snapshot["readers"] is None and all(snapshot.get(k) == v for k, v in pinned.items())


def routes(directory):
    router=APIRouter(prefix="/api/marketing-signals/opportunities")
    packages=AccountPackages(directory)

    @contextmanager
    def ledger():
        path=directory.root/"signals.sqlite3"
        if not path.is_file():
            raise HTTPException(404,"请先建立活动与机会")
        with closing(sqlite3.connect(path,timeout=15)) as db:
            db.row_factory=sqlite3.Row
            db.executescript("""
                PRAGMA foreign_keys=ON;
                CREATE TABLE IF NOT EXISTS match_run(id TEXT PRIMARY KEY,opportunity TEXT REFERENCES opportunity(id),
                    created TEXT NOT NULL, strategy TEXT NOT NULL, inputs TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS match_by_opportunity ON match_run(opportunity);
                CREATE TABLE IF NOT EXISTS match_result(run TEXT REFERENCES match_run(id),account TEXT,decision TEXT NOT NULL,
                    PRIMARY KEY(run,account));
                CREATE TABLE IF NOT EXISTS match_change(run TEXT,account TEXT,revision INTEGER,disposition TEXT,reason TEXT,
                    changed TEXT,PRIMARY KEY(run,account,revision),FOREIGN KEY(run,account) REFERENCES match_result(run,account));
            """)
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    def view(db,run,viewer):
        item=db.execute("SELECT * FROM match_run WHERE id=?",(run,)).fetchone()
        inputs = json.loads(item["inputs"])
        pinned = inputs["assets"]
        visible = visible_assets(directory.root, [a["id"] for a in pinned
                                 if a.get("readers") is None or viewer in a["readers"]], viewer)
        inputs["assets"] = [{key: a[key] for key in ("id", "version", "fact_version", "allowed")}
                            for a in pinned if a["id"] in visible]
        inputs["restrictedMaterials"] = len(inputs["assets"]) != len(pinned)
        results=[]
        for row in db.execute("SELECT * FROM match_result WHERE run=? ORDER BY rowid",(run,)):
            result=json.loads(row["decision"])
            changes=[dict(x) for x in db.execute("SELECT revision,disposition,reason,changed FROM match_change WHERE run=? AND account=? ORDER BY revision",(run,row["account"]))]
            result.update(history=changes, revision=len(changes),
                          effective=effective_disposition(result["status"], changes[-1] if changes else None))
            result["asset_refs"] = [ref for ref in result.get("asset_refs", []) if ref["id"] in visible]
            if viewer != row["account"]:
                result.update(evidence=[], counterexamples=[], privateEvidence=True)
                if result["status"] == "missing_material":
                    result["reason"] = "缺少可制作素材"
                for change in changes:
                    change["reason"] = "请切换至本号核对纠正依据"
            results.append(result)
        return {"id":run,"opportunity":item["opportunity"],"strategy":item["strategy"],"created":item["created"],
                "inputs":inputs,"decisions":results}

    @router.get("/{oid}/matches")
    def history(oid:UUID,request:Request):
        viewer = selected_account(directory, request)
        with ledger() as db:
            return [view(db,x[0],viewer) for x in db.execute("SELECT id FROM match_run WHERE opportunity=? ORDER BY rowid DESC",(str(oid),))]

    @router.post("/{oid}/matches")
    def rank(oid:UUID,b:MatchRequest,request:Request):
        viewer = selected_account(directory, request)
        with ledger() as db:
            opportunity=db.execute("""SELECT o.state,s.id signal,c.id campaign,c.budget_cents,r.ordinal,r.payload FROM opportunity o
                JOIN signal s ON s.id=o.signal JOIN campaign c ON c.id=s.campaign JOIN revision r ON r.signal=s.id
                WHERE o.id=? ORDER BY r.ordinal DESC LIMIT 1""",(str(oid),)).fetchone()
            if not opportunity:
                raise HTTPException(404,"找不到原机会")
            if opportunity["state"] in {"closed","merged","deferred","skipped"}:
                raise HTTPException(409,"机会已暂停、合并或结束，请先记录重开原因")
            signal=json.loads(opportunity["payload"])
            assets=snapshot_assets(directory.root,b.assets,viewer=viewer,check_viewer=True)
            budget=min(b.budget_cents,opportunity["budget_cents"])
            focus=set(map(str,b.focus))
            expand=set(map(str,b.expand))
            members=merged_inputs(db,str(oid))
            evidence=[signal["evidence"]]
            simulated=bool(signal.get("simulation"))
            for sid,revision in members.items():
                payload=db.execute("SELECT payload FROM revision WHERE signal=? AND ordinal=?",(sid,revision)).fetchone()
                member=json.loads(payload[0])
                simulated=simulated or bool(member.get("simulation"))
                evidence.append(member["evidence"])
            campaign=db.execute("SELECT * FROM campaign WHERE id=?",(opportunity["campaign"],)).fetchone()
            brief=_brief(db,campaign)
            topic=" ".join([b.topic,brief["goal"],*evidence])
            cue=terms(topic)
            sku=terms(b.sku)
            audience=terms(b.audience+" "+brief["audience"])
            with packages.db() as account_db:
                rows=list(account_db.execute("""SELECT a.id,a.platform,a.name,a.generation,COALESCE(h.active,0) version,v.body
                    FROM account a LEFT JOIN package_head h ON h.account=a.id LEFT JOIN package_version v
                    ON v.account=a.id AND v.version=h.active ORDER BY a.rowid"""))
            ids={r["id"] for r in rows}
            if (focus | expand)-ids:
                raise HTTPException(422,"所选范围包含不存在的经营账号")
            # Higher semantic evidence remains first. Among equal scores, spend
            # the bounded deep-evaluation slots on accounts least recently evaluated.
            last_evaluated = dict(db.execute("""SELECT account,max(rowid) FROM match_result
                WHERE json_extract(decision,'$.evaluated')=1 GROUP BY account"""))
            ranked=[]
            records=[]
            for row in rows:
                aid=row["id"]
                fields=json.loads(row["body"]) if row["body"] else EMPTY
                d={"account":aid,"bindingGeneration":row["generation"],"name":row["name"],"platform":row["platform"],"package_version":row["version"],
                   "status":"unsuitable","sources":[],"evidence":[],"counterexamples":[],"score":0,"recalled":False,
                   "evaluated":False,"cold_start":aid not in last_evaluated}
                usable=[a for a in assets if can_use(a,aid) and (not b.sku or a["sku"]==b.sku)]
                positive_cue=cue | terms(" ".join(a["description"] for a in usable))
                public_cue=cue | terms(" ".join(a["description"] for a in usable if a["readers"] is None))
                d["asset_refs"]=[{"id":a["id"],"version":a["version"],"whole":a["whole"],"fragments":a["fragments"]} for a in usable]
                records.append(d)
                if focus and aid not in focus and aid not in expand:
                    d.update(status="out_of_scope",reason="本次复评仅覆盖选定账号")
                    continue
                exclusions=phrases(fields["counterexamples"])
                bans=[p.partition("：")[2] for p in exclusions if p.startswith("禁区：") and p.partition("：")[2]]
                if assets and not usable:
                    d.update(status="hard_excluded",reason="输入素材没有本 SKU 可用于制作的权利")
                    continue
                matched_bans=[v for v in bans if v.lower() in topic.lower()]
                if matched_bans:
                    d.update(status="hard_excluded",reason="命中账号禁区",counterexamples=matched_bans)
                    continue
                profile=terms(" ".join(fields[k] for k in ("audience","preferences","rules","examples","skills")))
                channels=[("主题",cue & profile),("SKU",sku & profile),("受众",audience & terms(fields["audience"])),
                          ("正例",positive_cue & terms(fields["examples"]))]
                for channel,matched in channels:
                    if matched:
                        d["sources"].append(channel)
                        visible=matched & public_cue if channel=="正例" else matched
                        d["evidence"].append(channel+"："+("、".join(sorted(visible)[:5]) or "已授权片段与账号包相符"))
                        d["score"]+=len(matched)
                counter=[p for p in exclusions if not p.startswith("禁区：") and p.lower() in topic.lower()]
                d["counterexamples"]=counter
                if counter:
                    d["sources"].append("反例")
                    d["score"]-=len(counter)*2
                if aid in expand:
                    d["sources"].append("人工扩大")
                if not d["sources"]:
                    d["reason"]="账号包尚无匹配依据，可补充画像或人工扩大" if not row["version"] else "主题、SKU、受众和正例均未匹配"
                    continue
                d["recalled"]=True
                required=[p.partition("：")[2] for p in phrases(fields["rules"]) if p.startswith("必需素材：") and p.partition("：")[2]]
                ranked.append((d,required,counter,usable))
            ranked.sort(key=lambda item:(-item[0]["score"],last_evaluated.get(item[0]["account"],0),item[0]["account"]))
            for index,(d,required,counter,usable) in enumerate(ranked):
                if index>=b.k:
                    d.update(status="not_evaluated",reason="已召回；本轮深评名额已满")
                    continue
                d["evaluated"]=True
                missing=[p for p in required if not any(p.lower() in a["description"].lower() for a in usable)]
                if missing or not usable:
                    d.update(status="missing_material",reason="缺少可制作素材："+"、".join(missing or ["可用原件"]))
                elif counter:
                    d.update(status="unsuitable",reason="命中已登记反例")
                elif budget==0:
                    d.update(status="deferred_budget",reason="语义合格，本窗口预算为零")
                else:
                    d.update(status="eligible",reason="匹配证据与可制作素材满足当前账号包")
            run=str(uuid4())
            inputs={**b.model_dump(mode="json"),"assets":[pin_asset(a) for a in assets],"effective_budget_cents":budget,
                    "simulation":simulated, "eventId":f'{opportunity["signal"]}:{opportunity["ordinal"]}',
                    "decisionRevision":db.execute("SELECT COALESCE(MAX(id),0) FROM decision WHERE opportunity=?",(str(oid),)).fetchone()[0],
                    "brief_version":campaign["brief_version"],"members":members,
                    "campaign":opportunity["campaign"],"signal":opportunity["signal"],"signal_revision":opportunity["ordinal"]}
            db.execute("INSERT INTO match_run VALUES(?,?,?,?,?)",(run,str(oid),datetime.now(timezone.utc).isoformat(),STRATEGY,json.dumps(inputs,ensure_ascii=False)))
            db.executemany("INSERT INTO match_result VALUES(?,?,?)",[(run,d["account"],json.dumps(d,ensure_ascii=False)) for d in records])
            return view(db,run,viewer)

    @router.post("/{oid}/matches/{run}/{account}/correct")
    def correct(oid:UUID,run:UUID,account:UUID,b:Correct,request:Request):
        viewer = selected_account(directory, request)
        with ledger() as db:
            keys=(str(run),str(account))
            row=db.execute("""SELECT d.decision,r.inputs FROM match_result d JOIN match_run r ON d.run=r.id
                WHERE r.opportunity=? AND d.run=? AND d.account=?""",(str(oid),*keys)).fetchone()
            if not row:
                raise HTTPException(404,"候选不属于本次机会")
            prior=json.loads(row["decision"])
            if prior.get("bindingGeneration",0)!=directory.get(str(account))["bindingGeneration"]:
                raise HTTPException(409,"候选账号已换绑，请重新匹配")
            if prior["status"] in LOCKED_DECISIONS:
                raise HTTPException(409, "硬约束排除或本次范围外的账号须重新匹配")
            if viewer!=str(account):
                raise HTTPException(403,"请先切换至候选账号核对纠正依据")
            if prior["status"] in {"missing_material","not_evaluated"} and b.disposition=="eligible":
                raise HTTPException(409,"原权利、素材或深评条件未满足，请重新召回并评估")
            if b.disposition=="eligible" and (not prior["evaluated"] or json.loads(row["inputs"])["effective_budget_cents"]==0):
                raise HTTPException(409,"请先满足预算及深评条件")
            if b.disposition=="eligible":
                pinned=json.loads(row["inputs"])
                current=snapshot_assets(directory.root,[a["id"] for a in pinned["assets"]])
                live={a["id"]:a for a in current}
                if any(not unchanged(live[a["id"]],a) or not can_use(live[a["id"]],str(account))
                       for a in pinned["assets"] if can_use(a,str(account))):
                    raise HTTPException(409,"素材版本或权利已变化，请重新匹配")
            revision=db.execute("SELECT COUNT(*) FROM match_change WHERE run=? AND account=?",keys).fetchone()[0]
            if revision!=b.expected:
                raise HTTPException(409,"候选已被纠正，请刷新后重试")
            db.execute("INSERT INTO match_change VALUES(?,?,?,?,?,?)",(*keys,revision+1,b.disposition,b.reason,datetime.now(timezone.utc).isoformat()))
            return view(db,str(run),viewer)
    return router
