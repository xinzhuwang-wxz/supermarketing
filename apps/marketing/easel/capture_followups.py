"""Use visible account records to request one new shot for an existing work."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import sqlite3
from uuid import UUID, uuid5, NAMESPACE_URL

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field, ConfigDict, AwareDatetime

from . import asset_knowledge, sku_library
from .feedback_observations import Feedback, checksum
from .marketing_signals import signal_owners, visible_batches, QUESTION_PREFIX
from .operating_accounts_api import selected_account


class Followup(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    accountId: UUID
    generation: int = Field(ge=0, strict=True)
    source: str = Field(min_length=64, max_length=64)
    work: UUID
    sku: str = Field(min_length=1, max_length=500)
    variant: str = Field(min_length=1, max_length=500)
    action: str = Field(min_length=1, max_length=500)
    spec: str = Field(min_length=1, max_length=500)
    owner: str = Field(min_length=1, max_length=500)
    reviewer: str = Field(min_length=1, max_length=500)
    start: AwareDatetime
    deadline: AwareDatetime
    costCents: int = Field(ge=0, le=10**12)


@contextmanager
def reader(path):
    if not path.exists():
        yield None, set()
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        yield (
            db,
            {
                r[0]
                for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            },
        )


def options(root, account, generation):
    works = {}
    sources = {}
    products = []

    def add(kind, ref, token, label, **extra):
        key = checksum([kind, ref, token, account, generation])
        sources[key] = dict(key=key, kind=kind, ref=ref, label=label, **extra)

    with reader(root / "signals.sqlite3") as (db, tables):
        if "allocation_work" in tables:
            owners = signal_owners(db)
            for row in db.execute(
                """SELECT w.id,w.state,w.deadline,r.title,r.campaign,s.id signal,s.key,s.source,
                g.description gap FROM allocation_work w JOIN work_ref r ON w.id=r.id JOIN opportunity o ON o.id=w.opportunity
                JOIN signal s ON o.signal=s.id LEFT JOIN allocation_gap g ON g.work=w.id AND g.resolved=0
                WHERE w.account=? AND o.state NOT IN ('merged','closed','skipped') ORDER BY w.rowid DESC""",
                (account,),
            ):
                if owners.get(row["signal"], (account, generation)) != (
                    account,
                    generation,
                ):
                    continue
                if row["source"] == "batch" and not visible_batches(
                    root, account, row["key"]
                ):
                    continue
                if row["key"].startswith(QUESTION_PREFIX) and (
                    "feedback_question" not in tables
                    or not db.execute(
                        "SELECT 1 FROM feedback_question WHERE id=? AND account=?",
                        (row["key"][len(QUESTION_PREFIX) :], account),
                    ).fetchone()
                ):
                    continue
                works[row["id"]] = {
                    k: row[k]
                    for k in (
                        "id",
                        "state",
                        "deadline",
                        "title",
                        "campaign",
                        "signal",
                        "gap",
                    )
                }
        if "creative_review" in tables:
            for row in db.execute(
                """SELECT v.id,v.work,v.number,r.body FROM creative_version v JOIN creative_review r ON v.id=r.version
                 WHERE v.account=? AND json_extract(r.body,'$.decision')='changes' ORDER BY r.rowid DESC""",
                (account,),
            ):
                work = works.get(row["work"])
                if work:
                    review = json.loads(row["body"])
                    add(
                        "review",
                        review["reviewId"],
                        review,
                        work["title"]
                        + " v"
                        + str(row["number"])
                        + " · "
                        + review["part"]
                        + " · "
                        + review["note"],
                        version=row["id"],
                        work=row["work"],
                        campaign=work["campaign"],
                    )
        if "community_sample" in tables:
            for row in db.execute(
                """SELECT c.* FROM community_sample c WHERE c.pub IN
                (SELECT id FROM feedback_publication WHERE account=? UNION SELECT id FROM feedback_operation_publication WHERE account=?)
                ORDER BY c.rowid DESC""",
                (account, account),
            ):
                item = json.loads(row["body"])
                if item["status"] == "withdrawn":
                    continue
                pub = Feedback.publication(db, account, row["pub"])
                if pub.get("bindingGeneration") not in (None, generation):
                    continue
                work = works.get(pub.get("workId"))
                if pub.get("workId") and not work:
                    continue
                add(
                    "comment",
                    row["id"],
                    [item["text"], item["topic"], pub["source"]],
                    item["topic"] + " · " + item["text"],
                    publication=row["pub"],
                    simulation=pub["source"] == "simulation",
                    campaign=work["campaign"] if work else None,
                    work=pub.get("workId"),
                )
    with reader(root / "sku-library.sqlite3") as (db, tables):
        if "facts" in tables:
            products = [
                dict(r)
                for r in db.execute(
                    "SELECT sku,variant,MAX(version) version FROM facts GROUP BY sku,variant"
                )
            ]
        if "asset_assessment" in tables:
            for (asset,) in db.execute(
                "SELECT DISTINCT asset FROM asset_assessment WHERE account=? AND generation=?",
                (account, generation),
            ):
                try:
                    items = asset_knowledge.assessments(db, asset, account, generation)
                except HTTPException as exc:
                    if exc.status_code in (403, 404):
                        continue
                    raise
                current = sku_library.current(db, asset)
                for item in items:
                    add(
                        "assessment",
                        asset,
                        item,
                        current["name"]
                        + " · "
                        + item["purpose"]
                        + " · "
                        + item["decision"]
                        + " · "
                        + item["reason"],
                        sku=current["sku"],
                        variant=current["variant"],
                    )
    with reader(root / "skills-flow.sqlite3") as (db, tables):
        if "objects" in tables:
            from .rsi_flow import recent

            for (raw,) in db.execute(
                """SELECT l.body FROM objects l JOIN objects f ON f.account=l.account AND f.kind='flow'
                   AND f.id=json_extract(l.body,'$.scope.flowId')
                   WHERE l.account=? AND l.kind='rsi' AND json_extract(l.body,'$.scope.bindingGeneration')=?
                   AND json_extract(f.body,'$.activeVersion')=json_extract(l.body,'$.scope.version')""",
                (account, generation),
            ):
                ledger = json.loads(raw)
                for item in recent(ledger).values():
                    if item["kind"] in ("edit", "reject"):
                        add(
                            "workflow", item["id"], [ledger["scope"], item],
                            "工作流 v" + str(ledger["scope"]["version"]) + " · 运行 " + item["runId"][:8],
                            flowId=ledger["scope"]["flowId"], runId=item["runId"],
                        )
    return works, sources, products


def register(router, store):
    from .capture_planning import Brief, Need

    def scope(request):
        viewer = selected_account(store.directory, request)
        if not viewer:
            raise HTTPException(403, "请先选择受益经营账号")
        return viewer, store.directory.get(viewer)["bindingGeneration"]

    @router.get("/followups")
    def listing(request: Request):
        account, generation = scope(request)
        works, sources, products = options(store.root, account, generation)
        existing = []
        with store.db() as db:
            for row in db.execute(
                """SELECT f.*,s.id shot FROM capture_followup f JOIN shot s ON s.brief=f.brief
                        WHERE f.account=? AND f.generation=? ORDER BY f.rowid DESC""",
                (account, generation),
            ):
                if row["work"] in works:
                    existing.append(
                        dict(
                            source=row["source"],
                            work=row["work"],
                            shot=row["shot"],
                            stale=row["source"] not in sources,
                        )
                    )
        return dict(
            account=account,
            generation=generation,
            works=list(works.values()),
            sources=list(sources.values()),
            products=products,
            existing=existing,
        )

    @router.post("/followups")
    def create(req: Followup, request: Request):
        account, generation = scope(request)
        if (account, generation) != (str(req.accountId), req.generation):
            raise HTTPException(409, "账号或绑定已切换，请重新核对")
        works, sources, _ = options(store.root, account, generation)
        work = works.get(str(req.work))
        source = sources.get(req.source)
        if (
            not source
            or not work
            or source.get("campaign") not in (None, work["campaign"])
        ):
            raise HTTPException(409, "来源或受益工作已变化，请重新核对")
        if source.get("sku") and (req.sku, req.variant) != (
            source["sku"],
            source["variant"],
        ):
            raise HTTPException(409, "请使用原评价的商品变体")
        if req.deadline > datetime.fromisoformat(
            work["deadline"]
        ) or req.deadline <= datetime.now(timezone.utc):
            raise HTTPException(409, "请在原工作截止前安排补拍")
        kind = {
            "comment": "社区评论",
            "assessment": "素材用途评价",
            "review": "作品退改",
            "workflow": "工作流退改",
        }[source["kind"]]
        origin = dict(
            source=req.source,
            work=work["id"],
            account=account,
            generation=generation,
            label=kind,
            simulation=bool(source.get("simulation")),
        )
        brief = Brief(
            commandId=uuid5(
                NAMESPACE_URL, "capture:" + checksum(req.model_dump(mode="json"))
            ),
            campaignId=work["campaign"],
            sku=req.sku,
            variant=req.variant,
            start=req.start,
            deadline=req.deadline,
            costCents=req.costCents,
            owner=req.owner,
            reviewer=req.reviewer,
            needs=[
                Need(
                    accountId=req.accountId,
                    workId=work["id"],
                    use=("演练 · " if origin["simulation"] else "") + kind + "补拍",
                    action=req.action,
                    spec=req.spec,
                )
            ],
        )
        return store.create(brief, origin=origin)
