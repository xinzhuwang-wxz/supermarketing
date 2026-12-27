"""Per-binding editorial strategy snapshots. Estimates never reserve production resources."""

from datetime import datetime, timezone
import json
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .account_packages import AccountPackages

SCHEMA = """
CREATE TABLE IF NOT EXISTS content_strategy(
    account TEXT, generation INTEGER, version INTEGER, snapshot TEXT NOT NULL,
    PRIMARY KEY(account,generation,version));
CREATE TABLE IF NOT EXISTS campaign_strategy(
    campaign TEXT PRIMARY KEY REFERENCES campaign, account TEXT, generation INTEGER,
    version INTEGER, candidate INTEGER,
    FOREIGN KEY(account,generation,version) REFERENCES content_strategy,
    UNIQUE(account,generation,version,candidate));
"""
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]
Label = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Number = Annotated[int, Field(ge=0, le=10**12)]


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Origin(Strict):
    version: Number
    candidate: Number


class Format(Strict):
    name: Label
    production: int = Field(gt=0, le=10080)
    review: int = Field(gt=0, le=10080)
    cents: Number
    materials: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)
    ]


class Plan(Strict):
    package: Number
    goal: Text
    audience: Text
    role: Text
    success: Text
    production: Number
    review: Number
    cents: Number
    topics: list[Label] = Field(min_length=1, max_length=12)
    formats: list[Format] = Field(min_length=1, max_length=6)
    selected: list[Number] = Field(max_length=72)
    reason: Text
    notes: list[
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
    ] = Field(default_factory=list, max_length=72)


class Proposal(Strict):
    accountId: Label
    bindingGeneration: Number
    previous: Number
    plan: Plan


LABELS = dict(
    package="账号包",
    goal="经营目标",
    audience="受众",
    role="渠道角色",
    success="衡量方式",
    production="制作时间",
    review="审稿时间",
    cents="预算",
    topics="内容支柱",
    formats="格式与素材",
    selected="本周组合",
    reason="选择依据",
    notes="逐项理由",
)


def estimate(plan, prior):
    rows = [(topic, fmt) for topic in plan.topics for fmt in plan.formats]
    if len({(topic, fmt.name) for topic, fmt in rows}) != len(rows):
        raise HTTPException(422, "请合并同名主题或格式")
    if len(set(plan.selected)) != len(plan.selected) or any(
        i >= len(rows) for i in plan.selected
    ):
        raise HTTPException(422, "请核对候选组合")
    totals = {
        key: sum(getattr(rows[i][1], key) for i in plan.selected)
        for key in ("production", "review", "cents")
    }
    issues = [
        LABELS[key] + "超出上限"
        for key, value in totals.items()
        if value > getattr(plan, key)
    ]
    if plan.notes and len(plan.notes) != len(rows):
        raise HTTPException(422, "请逐项核对候选的取舍依据")
    # A deterministic suggestion, never a silent change to the operator's selection.
    remaining = {key: getattr(plan, key) for key in totals}
    decisions = []
    for index, (_, fmt) in enumerate(rows):
        chosen = index in plan.selected
        deficits = []
        for key, available in remaining.items():
            gap = getattr(fmt, key) - available
            if gap > 0:
                amount = f"¥{gap / 100:.2f}" if key == "cents" else f"{gap} 分钟"
                deficits.append(f"{LABELS[key]}还差 {amount}")
        if deficits:
            reason = "、".join(deficits)
        elif chosen:
            reason = f"可安排制作 {fmt.production} 分钟、审稿 {fmt.review} 分钟"
            for key in remaining:
                remaining[key] -= getattr(fmt, key)
        else:
            reason = "本周未列入组合"
        decisions.append(dict(defer=chosen and bool(deficits), reason=reason))
    if not plan.selected:
        issues.append("请至少选择一个候选")
    proposed = plan.model_dump()
    changes = [
        label
        for key, label in LABELS.items()
        if prior and prior["plan"].get(key, []) != proposed[key]
    ]
    if prior and not changes:
        issues.append("与当前策略相同")
    return dict(totals=totals, issues=issues, changes=changes, decisions=decisions)


def latest(db, scope):
    row = db.execute(
        "SELECT snapshot FROM content_strategy WHERE account=? AND generation=? "
        "ORDER BY version DESC LIMIT 1",
        scope,
    ).fetchone()
    return json.loads(row[0]) if row else None


def package(directory, scope):
    account, generation = scope
    if (
        directory is None
        or not account
        or directory.get(account)["bindingGeneration"] != generation
    ):
        raise HTTPException(409, "经营账号或绑定已变化，请重新选择")
    return AccountPackages(directory).pin(account)


def link(db, directory, idea, brief, campaign, *, replay=False):
    origin = brief.strategy
    scope = (brief.accountId, brief.bindingGeneration)
    if not origin:
        return
    if replay:
        row = db.execute(
            "SELECT account,generation,version,candidate FROM campaign_strategy WHERE campaign=?",
            (campaign,),
        ).fetchone()
        if not row or tuple(row) != (*scope, origin.version, origin.candidate):
            raise HTTPException(409, "该选题已有其他活动来源，请查回原简报")
        return
    if (
        not brief.accountId
        or idea.get("accountId") != brief.accountId
        or not brief.ideaRevision
    ):
        raise HTTPException(409, "请选择本账号的选题并核对版本")
    snapshot = latest(db, scope)
    if (
        not snapshot
        or origin.version != snapshot["version"]
        or origin.candidate not in snapshot["plan"]["selected"]
        or snapshot["plan"]["package"] != package(directory, scope)["version"]
    ):
        raise HTTPException(409, "策略或账号包已变化，请从当前策略重新选择")
    result = db.execute(
        "INSERT OR IGNORE INTO campaign_strategy VALUES(?,?,?,?,?)",
        (campaign, *scope, origin.version, origin.candidate),
    )
    if not result.rowcount:
        raise HTTPException(409, "这个候选已建立活动，请查回原简报")


def origins(db, account, generation):
    """Only the original binding sees the private planning inputs."""
    if (
        not account
        or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='campaign_strategy'"
        ).fetchone()
    ):
        return {}
    return {
        row["campaign"]: dict(
            version=row["version"],
            candidate=row["candidate"],
            package=row["package"],
            goal=row["goal"],
        )
        for row in db.execute(
            "SELECT s.campaign,s.version,s.candidate,json_extract(v.snapshot,'$.plan.package') package,"
            "json_extract(v.snapshot,'$.plan.goal') goal FROM campaign_strategy s "
            "JOIN content_strategy v USING(account,generation,version) WHERE s.account=? AND s.generation=?",
            (account, generation),
        )
    }


def routes(database, directory, active):
    router = APIRouter()

    def check(request, account, generation):
        if not account or active(request) != account:
            raise HTTPException(403, "请先选择策略所属的经营账号")
        return package(directory, (account, generation))

    @router.get("/strategy")
    def history(
        request: Request, response: Response, accountId: str, bindingGeneration: int
    ):
        response.headers["Cache-Control"] = "private, no-store"
        scope = (accountId, bindingGeneration)
        with database() as db:
            current = check(request, *scope)
            versions = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT snapshot FROM content_strategy WHERE account=? AND generation=? ORDER BY version DESC",
                    scope,
                )
            ]
            links = [
                dict(r)
                for r in db.execute(
                    "SELECT s.version,s.candidate,c.id,c.title,c.idea,c.brief_version FROM campaign_strategy s "
                    "JOIN campaign c ON c.id=s.campaign WHERE s.account=? AND s.generation=?",
                    scope,
                )
            ]
            return dict(
                versions=versions,
                links=links,
                package=current["version"],
                defaults={
                    key: current["fields"].get(key, "")
                    for key in ("goal", "audience", "positioning", "measurement")
                },
            )

    def evaluate(request, body, save):
        scope = (body.accountId, body.bindingGeneration)
        with database() as db:
            current = check(request, *scope)
            prior = latest(db, scope)
            if (
                body.previous != (prior["version"] if prior else 0)
                or body.plan.package != current["version"]
            ):
                raise HTTPException(409, "策略或账号包已更新，请重新读取后比较")
            result = estimate(body.plan, prior)
            if save:
                if result["issues"]:
                    raise HTTPException(409, "、".join(result["issues"]))
                version = body.previous + 1
                entry = dict(
                    version=version,
                    changed=datetime.now(timezone.utc).isoformat(),
                    plan=body.plan.model_dump(),
                    **result,
                )
                db.execute(
                    "INSERT INTO content_strategy VALUES(?,?,?,?)",
                    (*scope, version, json.dumps(entry, ensure_ascii=False)),
                )
                return entry
            return result

    @router.post("/strategy/preview")
    def preview(body: Proposal, request: Request):
        return evaluate(request, body, False)

    @router.post("/strategy")
    def publish(body: Proposal, request: Request):
        return evaluate(request, body, True)

    return router
