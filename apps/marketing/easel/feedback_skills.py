"""Deterministic built-in reviews of one exact work window. No provider or external access."""

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from .feedback_observations import checksum, latest_observations, now
from .feedback_pages import anchor
from .manual_deliveries import encoded

SCRIPTS = {
    "skill-data-tracker": ("track.py", "sample-report", "--output", "sample.md"),
    "skill-post-scorer": ("score.py", "top"),
    "skill-social-performance-review": ("review.py", "score"),
    "skill-comment-insights": ("comment_insights.py", "analyze", "--reviewed"),
    "roi-calculator": ("calc.py",),
}


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    accountId: UUID
    generation: StrictInt
    skill: str
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    ad: StrictInt | None = Field(default=None, ge=0)
    production: StrictInt | None = Field(default=None, ge=0)
    labor: StrictInt | None = Field(default=None, ge=0)
    comments: StrictInt | None = Field(default=None, ge=0, le=10**15)
    shares: StrictInt | None = Field(default=None, ge=0, le=10**15)
    proof: str = Field(default="", max_length=300)
    labels: dict[
        str, Literal["question", "praise", "improvement", "complaint", "other"]
    ] = Field(default_factory=dict, max_length=500)


def samples(db, pid, start, end):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='community_sample'"
    ).fetchone():
        return []
    results = []
    for row in db.execute(
        "SELECT body FROM community_sample WHERE pub=? ORDER BY id", (pid,)
    ):
        sample = json.loads(row[0])
        if sample["status"] == "withdrawn":
            continue
        try:
            stamp = datetime.fromisoformat(sample["time"])
        except (ValueError, TypeError):
            continue
        if stamp.tzinfo is not None and start <= stamp < end:
            results.append(
                dict(
                    id=sample["id"],
                    revision=sample["revision"],
                    content=sample["text"],
                    date=stamp.astimezone(timezone.utc).date().isoformat(),
                )
            )
    return results


def windows(store, db, account, generation, skill):
    grouped = {}
    publications = {}
    for digest, item in latest_observations(db, account).values():
        pid = item.get("publicationId")
        if not pid:
            continue
        if pid not in publications:
            publications[pid] = store.publication(db, account, pid)
        pub = publications[pid]
        if pub.get("bindingGeneration") != generation:
            continue
        start, end = item["windowStart"], item["windowEnd"]
        basis = item.get(
            "observationBasis",
            "simulation"
            if item["source"] == "simulation" or pub["source"] == "simulation"
            else "observed",
        )
        group = grouped.setdefault((pid, start, end, basis), {})
        group[item["metric"]] = dict(
            digest=digest,
            value=item["value"],
            revision=item["revision"],
            event=item["eventId"],
        )
    for (pid, start, end, basis), readings in grouped.items():
        pub = publications[pid]
        published = anchor(store, db, account, pub)
        if not published:
            continue
        entry = dict(
            publicationId=pid,
            operationId=pub.get("operationId") or pub.get("deliveryId"),
            versionId=pub.get("versionId"),
            title=pub["actualTitle"],
            link=pub["workLink"],
            platform=pub["platform"],
            published=published,
            start=start,
            end=end,
            basis=basis,
            readings=readings,
        )
        if skill == "skill-comment-insights":
            entry["samples"] = samples(
                db, pid, datetime.fromisoformat(start), datetime.fromisoformat(end)
            )
        yield {**entry, "digest": checksum(entry)}


def inputs(req, entry):
    def value(metric):
        return entry["readings"].get(metric, {}).get("value")

    if req.skill == "skill-data-tracker":
        if "plays" not in entry["readings"]:
            raise HTTPException(422, "请先记录播放量或缺报原因")
        return dict(
            metric="播放量",
            samples=[
                dict(
                    label=entry["title"], sampled_at=entry["end"], value=value("plays")
                )
            ],
        )
    if req.skill == "roi-calculator":
        if (
            None
            in (
                req.ad,
                req.production,
                req.labor,
                value("cost_fen"),
                value("revenue_fen"),
            )
            or not req.proof
        ):
            raise HTTPException(422, "请核对账单、成本和收入")
        if req.ad + req.production + req.labor != value("cost_fen"):
            raise HTTPException(409, "费用分项之和与本窗口成本不一致")
        if not req.ad:
            raise HTTPException(
                422, "此技能的有机模式不计投放回报，请在窗口报告复算总成本回报"
            )
        return dict(
            ads=req.ad / 100,
            other=(req.production + req.labor) / 100,
            revenue=value("revenue_fen") / 100,
        )
    if req.skill == "skill-comment-insights":
        if not entry["samples"] or set(req.labels) != {
            r["id"] for r in entry["samples"]
        }:
            raise HTTPException(422, "请逐条复核窗口内带时区的评论")
        return dict(
            sample_kind="synthetic" if entry["basis"] == "simulation" else "observed",
            source=entry["publicationId"],
            observation_window=dict(
                start=entry["start"][:10], end=entry["end"][:10], timezone="UTC"
            ),
            comments=[{**s, "labels": [req.labels[s["id"]]]} for s in entry["samples"]],
        )
    if req.comments is None or not req.proof:
        raise HTTPException(422, "请填写评论总量及平台依据")
    post = dict(title=entry["title"], likes=value("work_likes"), comments=req.comments)
    if req.skill == "skill-post-scorer":
        if post["likes"] is None:
            raise HTTPException(422, "当前窗口缺少点赞量，无法评分")
        return [post]
    day = (
        datetime.fromisoformat(entry["published"])
        .astimezone(timezone.utc)
        .date()
        .isoformat()
    )
    return dict(
        platform=entry["platform"],
        account_id=str(req.accountId),
        month=day[:7],
        posts=[
            dict(
                **post,
                post_id=entry["publicationId"],
                date=day,
                views=value("views"),
                impressions=value("impressions"),
                shares=req.shares,
                saves=value("saves"),
            )
        ],
    )


def script_path(skill):
    if skill not in SCRIPTS:
        raise HTTPException(404, "此技能未接入作品窗口")
    return (
        Path(__file__).resolve().parents[1]
        / "skills"
        / "builtin"
        / skill
        / "scripts"
        / SCRIPTS[skill][0]
    )


def run(skill, payload):
    script = script_path(skill)
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        (folder / "input.json").write_text(encoded(payload), encoding="utf-8")
        args = list(SCRIPTS[skill][1:])
        if skill == "roi-calculator":
            for key, value in payload.items():
                args.extend(["--" + key.replace("_", "-"), str(value)])
        else:
            args.extend(["--input", "input.json"])
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(script), *args],
                cwd=folder,
                timeout=10,
                env={"HOME": directory, "SUPERMARKETING_OUTPUTS_DIR": directory},
                capture_output=True,
                check=True,
            )
            if skill == "skill-data-tracker":
                return (folder / "sample.md").read_text(encoding="utf-8")
            report = json.loads(result.stdout)
            if skill == "roi-calculator":
                report["metrics"] = dict(total_cost=float(report["cost"]), revenue=payload["revenue"],
                                         roi_pct=round(float(report["ROI"]) * 100, 6))
            return report
        except (OSError, ValueError, subprocess.SubprocessError):
            raise HTTPException(422, "本地计算未完成，请核对样本与内置技能") from None


def tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS feedback_skill_result(
        id TEXT PRIMARY KEY, account TEXT,generation INTEGER,skill TEXT,body TEXT)""")


def routes(router, store, actor, verify):
    @router.get("/skill-results")
    def listing(skill: str, request: Request):
        if skill != "skill-publish-log":
            script_path(skill)
        account = actor(request)
        generation = store.directory.get(account)["bindingGeneration"]
        with store.db() as db:
            tables(db)
            entries = list(windows(store, db, account, generation, skill))
            results = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT body FROM feedback_skill_result WHERE account=? AND generation=? AND skill=? ORDER BY rowid DESC",
                    (account, generation, skill),
                )
            ]
            verify(request, account, generation)
            return dict(
                accountId=account,
                generation=generation,
                entries=entries,
                results=results,
            )

    @router.post("/skill-results")
    def execute(req: Review, request: Request):
        account = actor(request, req.accountId)
        verify(request, account, req.generation)
        script = script_path(req.skill)
        if not script.is_file():
            raise HTTPException(409, "本机未安装此内置技能")

        def current(db):
            for entry in windows(store, db, account, req.generation, req.skill):
                if entry["digest"] == req.digest:
                    return entry
            raise HTTPException(409, "读数、版本或评论已变化，请重新读取窗口")

        with store.db() as db:
            tables(db)
            entry = current(db)
            command = req.model_dump(mode="json")
            identifier = checksum([command, script.read_text(encoding="utf-8")])
            prior = db.execute(
                "SELECT body FROM feedback_skill_result WHERE id=?", (identifier,)
            ).fetchone()
            if prior:
                verify(request, account, req.generation)
                return json.loads(prior[0])
        payload = inputs(req, entry)
        result = run(req.skill, payload)
        body = dict(
            id=identifier, at=now(), entry=entry, request=command, result=result
        )
        with store.db() as db:
            current(db)
            verify(request, account, req.generation)
            db.execute(
                "INSERT OR IGNORE INTO feedback_skill_result VALUES(?,?,?,?,?)",
                (identifier, account, req.generation, req.skill, encoded(body)),
            )
            return json.loads(
                db.execute(
                    "SELECT body FROM feedback_skill_result WHERE id=?", (identifier,)
                ).fetchone()[0]
            )
