"""Account-scoped campaign projection. Checkpoints pin evidence IDs, never live decisions."""

from contextlib import closing
import json
import sqlite3
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from . import effect_recovery, work_run_plan
from .creative_versions import CreativeStore
from .operating_accounts import AccountDirectory
from .feedback_observations import (
    Feedback,
    METRICS,
    checksum,
    latest_observations,
    now,
    rehearsal_deliveries,
)


class Checkpoint(BaseModel):
    account: UUID
    generation: int = Field(ge=0, strict=True)
    digest: str
    note: str = Field(min_length=1, max_length=500)


def tables(db):
    return {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def external(root, cid, account, generation, owned):
    shots = {}
    entries = {}
    for kind, path in (
        ("capture", root / "capture.sqlite3"),
        ("channel", root / "publication-calendar" / "calendar.sqlite3"),
    ):
        if not path.is_file() or not owned:
            continue
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            names = tables(db)
            if kind == "capture" and "shot" in names:
                for row in db.execute(
                    "SELECT id,body FROM shot WHERE json_extract(body,'$.campaignId')=?",
                    (cid,),
                ):
                    body = json.loads(row["body"])
                    beneficiaries = {
                        b.get("workId")
                        for b in body["beneficiaries"]
                        if b["accountId"] == account
                    }
                    for wid in beneficiaries & owned:
                        accepted = "capture_receipt" in names and bool(
                            db.execute(
                                "SELECT 1 FROM capture_receipt WHERE shot=? AND accepted=1",
                                (row["id"],),
                            ).fetchone()
                        )
                        shots.setdefault(wid, []).append(
                            dict(
                                id=row["id"],
                                action=body["action"],
                                accepted=accepted,
                                simulation=bool(body.get("simulation")),
                            )
                        )
            if kind == "channel" and "entry" in names:
                for row in db.execute(
                    "SELECT * FROM entry WHERE account=? ORDER BY rowid DESC",
                    (account,),
                ):
                    if row["work"] not in owned:
                        continue
                    descriptor = json.loads(row["descriptor"])
                    if (
                        descriptor.get("generation") != generation
                        or descriptor.get("workId") != row["work"]
                    ):
                        continue
                    effect, conflict = (
                        effect_recovery.stored_effect(db, row)
                        if "effect" in names
                        else (None, False)
                    )
                    status = row["state"]
                    if conflict or (
                        not effect and status in ("draft", "accepted", "published")
                    ):
                        status = "unknown"
                    entries.setdefault(row["work"], []).append(
                        dict(
                            id=row["id"],
                            operation=row["operation"],
                            version=descriptor.get("versionId"),
                            state=status,
                            mode=descriptor.get("mode"),
                        )
                    )
    return shots, entries


def feedback(db, names, account, deliveries, operations, generation):
    publications = {}
    for table in ("feedback_publication", "feedback_operation_publication"):
        if table not in names:
            continue
        for row in db.execute(
            f"SELECT id,body FROM {table} WHERE account=? ORDER BY rowid DESC",
            (account,),
        ):
            body = json.loads(row["body"])
            if body.get("bindingGeneration") not in (None, generation):
                continue
            ref = (
                deliveries.get(body.get("deliveryId"))
                if table == "feedback_publication"
                else operations.get(body.get("operationId"))
            )
            if (
                not ref
                or ref.get("simulation")
                and body.get("source") != "simulation"
                or body.get("workId") not in (None, ref["work"])
                or body.get("versionId") not in (None, ref["version"])
            ):
                continue
            publications[row["id"]] = dict(
                id=row["id"],
                work=ref["work"],
                version=ref["version"],
                title=body["actualTitle"],
                source=body["source"],
                metrics=[],
            )
    if publications and {"feedback_observation", "feedback_publication"} <= names:
        for position, (_, item) in latest_observations(db, account).items():
            pub = publications.get(item.get("publicationId"))
            definition = METRICS.get(item.get("metric"))
            if not pub or not definition or item.get("scope") != "work":
                continue
            value = Feedback.calculate(definition, [item])["value"]
            pub["metrics"].append(
                dict(
                    id=item["observationId"],
                    metric=definition["name"],
                    unit=definition["unit"],
                    value=value,
                    basis=position[0],
                    source=item["source"],
                    start=item["windowStart"],
                    end=item["windowEnd"],
                    revision=item["revision"],
                    reason=item.get("reason", ""),
                )
            )
    return publications


def project(db, root, ledger, cid, account, generation):
    campaign = next((c for c in ledger["campaigns"] if c["id"] == cid), None)
    if not campaign:
        raise HTTPException(404, "当前范围没有此活动")
    rows = [w for w in ledger["works"] if w["campaign"] == cid and w["account"]]
    owned = {w["id"] for w in rows if w["account"] == account}
    names = tables(db)
    shots, entries = external(root, cid, account, generation, owned)
    versions = {}
    deliveries = {}
    operations = {}
    historical = 0
    if "creative_version" in names:
        directory = AccountDirectory(root)
        directory.root = root
        store = CreativeStore(directory)
        for row in db.execute(
            """SELECT v.* FROM creative_version v JOIN work_ref r ON r.id=v.work
                WHERE r.campaign=? AND v.account=? ORDER BY v.number DESC""",
            (cid, account),
        ):
            if row["work"] not in owned:
                continue
            reviews, approval = store.approval(db, row["id"])
            status = store.delivery_status(db, row, approval=approval)
            preview = next((r for r in reversed(reviews) if r.get("stage") == "preview"), None)
            versions[row["id"]] = dict(
                id=row["id"],
                work=row["work"],
                run=row["run"],
                number=row["number"],
                title=json.loads(row["body"]).get("title"),
                approved=status["eligible"],
                reviewId=approval["reviewId"] if approval else None,
                previewReviewId=preview["reviewId"] if preview and preview["decision"] == "approve" else None,
                reviewRevision=len(reviews),
                eligibilityReason=status.get("reason"),
                rework=sum(r["decision"] == "changes" for r in reviews),
            )
    if "manual_delivery" in names:
        simulated = rehearsal_deliveries(db, account)
        for row in db.execute(
            "SELECT id,work,version,generation FROM manual_delivery WHERE account=? ORDER BY rowid DESC",
            (account,),
        ):
            if (
                row["work"] not in owned
                or versions.get(row["version"], {}).get("work") != row["work"]
            ):
                continue
            if row["generation"] != generation:
                historical += 1
                continue
            event = db.execute(
                "SELECT action,link FROM manual_delivery_event WHERE delivery=? ORDER BY seq DESC LIMIT 1",
                (row["id"],),
            ).fetchone()
            state = (
                "prepared"
                if not event
                else "handoff"
                if event["action"] != "confirm"
                else "confirmed"
                if event["link"]
                else "missing_link"
            )
            deliveries[row["id"]] = dict(
                id=row["id"],
                work=row["work"],
                version=row["version"],
                state=state,
                simulation=row["id"] in simulated,
            )
    for wid, events in entries.items():
        for event in events:
            if (
                event["state"] == "published"
                and event["mode"] == "live"
                and versions.get(event["version"], {}).get("work") == wid
            ):
                operations[event["operation"]] = {
                    "work": wid,
                    "version": event["version"],
                }
    pubs = feedback(db, names, account, deliveries, operations, generation)
    works = []
    for w in rows:
        wid = w["id"]
        work = dict(
            id=wid,
            title=w["title"],
            signal=w["signal"],
            state=w["state"],
            owned=wid in owned,
        )
        works.append(work)
        if wid not in owned:
            continue
        work.update(
            shots=shots.get(wid, []),
            channels=entries.get(wid, []),
            runs=[],
            versions=[v for v in versions.values() if v["work"] == wid],
            deliveries=[v for v in deliveries.values() if v["work"] == wid],
            publications=[v for v in pubs.values() if v["work"] == wid],
        )
        gap = db.execute(
            "SELECT description FROM allocation_gap WHERE work=? AND resolved=0", (wid,)
        ).fetchone()
        decision = db.execute(
            """SELECT d.detail FROM allocation_decision d JOIN allocation a ON a.id=d.allocation
                WHERE d.work=? AND d.account=? ORDER BY a.rowid DESC LIMIT 1""",
            (wid, account),
        ).fetchone()
        work["gap"] = gap[0] if gap else None
        work["assignedBrief"] = (
            json.loads(decision[0]).get("brief_version", 1) if decision else None
        )
        if "work_run" in names:
            for run in db.execute(
                "SELECT id,work,state,revision FROM work_run WHERE work=? AND account=? ORDER BY rowid DESC",
                (wid, account),
            ):
                changes = work_run_plan.changes(db, run)
                nodes = [
                    dict(r)
                    for r in db.execute(
                        "SELECT label,state FROM work_run_node WHERE run=? AND state!='adopted' ORDER BY rowid",
                        (run["id"],),
                    )
                ]
                minutes = db.execute(
                    """SELECT SUM(json_extract(detail,'$.minutes')) FROM work_run_event
                    WHERE run=? AND kind='human_adopted'""",
                    (run["id"],),
                ).fetchone()[0]
                work["runs"].append(
                    dict(
                        id=run["id"],
                        state=run["state"],
                        revision=run["revision"],
                        brief=changes,
                        nodes=nodes,
                        minutes=minutes,
                    )
                )
    signal_ids = {s["id"] for s in ledger["signals"] if s["campaign"] == cid}
    pending = [
        p for p in ledger["pending"] if p["href"].rsplit("/", 1)[-1] in signal_ids
    ]
    result = dict(
        account=account,
        generation=generation,
        campaign=cid,
        goal=campaign["goal"],
        success=campaign["success"],
        brief=campaign["brief_version"],
        works=works,
        pending=pending,
        historical=historical,
        counts=dict(
            works=len(owned),
            versions=len(versions),
            deliveries=len(deliveries),
            simulatedDeliveries=sum(d["simulation"] for d in deliveries.values()),
            simulatedPublications=sum(
                p["source"] == "simulation" for p in pubs.values()
            ),
            simulatedChannels=sum(
                e["mode"] == "simulation" and e["state"] == "published"
                for events in entries.values()
                for e in events
            ),
            published=len(operations),
            publications=len(pubs),
            observed=sum(
                any(
                    m["basis"] == "observed" and m["value"] is not None
                    for m in p["metrics"]
                )
                for p in pubs.values()
            ),
        ),
    )
    result["digest"] = checksum({**result, "works": [w for w in works if w["owned"]]})
    return result


def register(router, root, database, ideas, active, context, overview):
    def review(cid, request, checkpoint=None):
        account, generation = context(active(request))
        if checkpoint and (
            str(checkpoint.account) != account or checkpoint.generation != generation
        ):
            raise HTTPException(409, "账号或绑定已变化，请重新读取活动")
        with database() as db:
            ledger = overview(db, root, ideas, account, generation)
            result = project(db, root, ledger, str(cid), account, generation)
            if context(active(request)) != (account, generation):
                raise HTTPException(409, "读取期间账号或绑定已变化，请刷新")
            if checkpoint:
                if not checkpoint.note.strip() or not result["counts"]["works"]:
                    raise HTTPException(422, "请核对本号工作并填写归档决定")
                if result["digest"] != checkpoint.digest:
                    raise HTTPException(409, "复盘依据已变化，请刷新后再归档")
                db.execute("""CREATE TABLE IF NOT EXISTS campaign_checkpoint(campaign TEXT,account TEXT,generation INTEGER,
                    digest TEXT,body TEXT,PRIMARY KEY(campaign,account,generation,digest))""")
                pins = {
                    w["id"]: {
                        k: [v["id"] for v in w[k]]
                        for k in ("runs", "versions", "deliveries", "publications")
                    }
                    for w in result["works"]
                    if w["owned"]
                }
                snapshot = dict(
                    at=now(),
                    note=checkpoint.note.strip(),
                    brief=result["brief"],
                    goal=result["goal"],
                    counts=result["counts"],
                    pins=pins,
                    versions={
                        v["id"]: v["number"]
                        for w in result["works"]
                        for v in w.get("versions", [])
                    },
                    operations=[
                        v["operation"]
                        for w in result["works"]
                        for v in w.get("channels", [])
                    ],
                    reviewSnapshots={
                        v["id"]: {key: v[key] for key in (
                            "reviewId", "previewReviewId", "reviewRevision", "approved", "eligibilityReason"
                        )}
                        for w in result["works"]
                        for v in w.get("versions", [])
                    },
                    adopted=[
                        v["id"]
                        for w in result["works"]
                        for v in w.get("versions", [])
                        if v["approved"]
                    ],
                    observations=[
                        m["id"]
                        for w in result["works"]
                        for p in w.get("publications", [])
                        for m in p["metrics"]
                    ],
                )
                old = db.execute(
                    "SELECT body FROM campaign_checkpoint WHERE campaign=? AND account=? AND generation=? AND digest=?",
                    (str(cid), account, generation, result["digest"]),
                ).fetchone()
                if old and json.loads(old[0])["note"] != snapshot["note"]:
                    raise HTTPException(409, "这次复盘已归档其他结论，请刷新查看原决定")
                db.execute(
                    "INSERT OR IGNORE INTO campaign_checkpoint VALUES(?,?,?,?,?)",
                    (
                        str(cid),
                        account,
                        generation,
                        result["digest"],
                        json.dumps(snapshot, ensure_ascii=False),
                    ),
                )
            result["archives"] = []
            if "campaign_checkpoint" in tables(db):
                visible = {w["id"] for w in result["works"] if w["owned"]}
                for row in db.execute(
                    "SELECT digest,body FROM campaign_checkpoint WHERE campaign=? AND account=? AND generation=? ORDER BY rowid DESC",
                    (str(cid), account, generation),
                ):
                    item = json.loads(row["body"])
                    if set(item["pins"]) <= visible:
                        item["metrics"] = []
                        for oid in item["observations"]:
                            record = db.execute(
                                "SELECT body FROM feedback_observation WHERE id=? AND account=?",
                                (oid, account),
                            ).fetchone()
                            if not record:
                                continue
                            obs = json.loads(record[0])
                            if not any(
                                obs["publicationId"] in pin["publications"]
                                for pin in item["pins"].values()
                            ):
                                continue
                            definition = METRICS.get(obs["metric"])
                            if not definition:
                                continue
                            item["metrics"].append(
                                dict(
                                    id=oid,
                                    metric=definition["name"],
                                    unit=definition["unit"],
                                    value=Feedback.calculate(definition, [obs])[
                                        "value"
                                    ],
                                    basis=obs.get("observationBasis", "unknown"),
                                    source=obs["source"],
                                    start=obs["windowStart"],
                                    end=obs["windowEnd"],
                                    revision=obs["revision"],
                                    reason=obs.get("reason", ""),
                                )
                            )
                        result["archives"].append({**item, "digest": row["digest"]})
            result["at"] = now()
            return result

    @router.get("/campaigns/{cid}/review")
    def read(cid: UUID, request: Request):
        return review(cid, request)

    @router.post("/campaigns/{cid}/review")
    def save(cid: UUID, request: Request, body: Checkpoint):
        return review(cid, request, body)
