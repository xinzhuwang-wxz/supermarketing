"""Convert verified, account-owned observations into short-lived internal cases."""

from collections import Counter
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from uuid import UUID

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import node_memory, sku_library
from .feedback_observations import Feedback, checksum
from .node_context import NodeContext


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accountId: UUID
    publicationId: UUID | None = None
    reportId: UUID | None = None
    versionId: UUID | None = None

    @model_validator(mode="after")
    def one_source(self):
        if bool(self.versionId) == bool(self.publicationId) or bool(self.publicationId) != bool(self.reportId):
            raise ValueError("请选择一个审稿版本，或一份报告中的具体作品")
        return self

    def ref(self):
        return self.model_dump(
            mode="json", include={"publicationId", "reportId", "versionId"}, exclude_none=True
        )


class Extract(Source):
    commandId: UUID
    bindingGeneration: int = Field(ge=0)
    sourceDigest: str = Field(pattern=r"^[a-f0-9]{64}$")
    conditions: str = Field(min_length=1, max_length=400)
    days: int = Field(ge=1, le=30)
    correctionOf: UUID | None = None
    correctionRevision: int | None = Field(default=None, ge=1)


def require(condition, reason):
    if not condition:
        raise HTTPException(409, reason)


@contextmanager
def signals(db):
    # Node execution may already own a writer in signals. Read only committed evidence.
    root = Path(db.execute("PRAGMA database_list").fetchone()[2]).parent
    try:
        with closing(sqlite3.connect((root / "signals.sqlite3").as_uri() + "?mode=ro", uri=True)) as ledger:
            ledger.row_factory = sqlite3.Row
            ledger.execute("BEGIN")
            yield ledger
    except (sqlite3.Error, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(409, "来源记录暂不可核对，请重新读取作品和报告") from exc


def work_source(db, ledger, account, version, generation):
    row = ledger.execute(
        """SELECT v.*,w.campaign FROM creative_version v JOIN work_ref w ON w.id=v.work
                            WHERE v.account=? AND v.id=?""",
        (account, version),
    ).fetchone()
    require(row, "本号无此作品版本")
    body = json.loads(row["body"])
    manifest = body["sourceRun"]["manifestId"]
    origin = db.execute(
        """SELECT m.refs,m.gaps,s.metadata FROM node_manifest m LEFT JOIN node_selection s ON s.manifest=m.id
                       WHERE m.account=? AND m.id=? AND m.work=?""",
        (account, manifest, row["work"]),
    ).fetchone()
    require(origin and not json.loads(origin["gaps"]), "原制作依据缺失")
    require(
        json.loads(origin["metadata"] or "{}").get("bindingGeneration", 0) == generation, "原制作账号绑定已变化"
    )
    # Check asset lineage and the exact annotation again without replaying the old draft.
    for ref in json.loads(origin["refs"]):
        if ref["kind"] in ("asset", "fragment", "style", "fact", "brand", "assessment"):
            NodeContext.read(db, ref, account, "production")
        elif ref["kind"] == "memory":
            original = node_memory.one(db, account, ref["key"])
            require(
                original["revision"] == ref["version"]
                and original["bindingGeneration"] == generation
                and not node_memory.reason(original, "production", datetime.now(timezone.utc).timestamp()),
                "原稿取用的经验已失效",
            )
            if not original.get("feedbackRef"):
                node_memory.verify_source(db, account, original, "production")
    materials = body.get("materials", {})
    for name in ("detailPhoto", "interview", "replacementCover"):
        material = materials.get(name)
        if material:
            asset = sku_library.allow(db, material["assetId"], "production", account)
            require(
                material.get("sha256", asset["digest"]) == asset["digest"]
                and material.get("assetVersion", asset["version"]) == asset["version"],
                "作品素材已变化",
            )
    return row


def rework(ledger, account, row):
    reviews = [
        json.loads(r[0])
        for r in ledger.execute(
            """SELECT r.body FROM creative_review r
        JOIN creative_version v ON v.id=r.version WHERE v.account=? AND v.work=? AND v.number<=?
        ORDER BY v.number,r.rowid""",
            (account, row["work"], row["number"]),
        )
    ]
    changes = [
        r
        for r in reviews
        if r["decision"] == "changes" and r.get("note", "").strip() and r.get("actor", "").strip()
    ]
    labels = {"whole": "整稿", "cover": "封面", "paragraph": "正文", "frame": "图卡"}
    counts = Counter(labels.get(r["part"].split(":")[0], "其他") for r in changes)
    return changes, "、".join(f"{k} {v} 次" for k, v in counts.items())


def resolve(db, account, ref):
    generation = node_memory.generation(db, account)
    with signals(db) as ledger:
        if "versionId" in ref:
            row = work_source(db, ledger, account, ref["versionId"], generation)
            head = ledger.execute(
                "SELECT MAX(number) FROM creative_version WHERE account=? AND work=?", (account, row["work"])
            ).fetchone()[0]
            require(row["number"] == head, "本版已有新稿，请从最新版复核返工依据")
            reviews, summary = rework(ledger, account, row)
            require(reviews, "本工作尚无具名返工意见")
            facts = f"截至作品 v{head}，记录返工 {len(reviews)} 次，涉及{summary}。"
            return dict(
                subject="审稿返工",
                text=facts,
                source="本号审稿记录",
                purpose="review",
                gap=f"核查{summary}的返工原因，比较修订前后的审阅结果和工时。",
                workId=row["work"],
                campaignId=row["campaign"],
                reviewIds=[r["reviewId"] for r in reviews],
                digest=checksum([account, generation, row["id"], reviews]),
            )
        pub = Feedback.publication(ledger, account, ref["publicationId"])
        require(
            pub["accountId"] == account and pub.get("bindingGeneration") == generation,
            "作品所属账号或绑定代次已变化",
        )
        require(pub.get("source") != "simulation", "演练作品不进入本号经验")
        report, basis = Feedback.current_work_report(ledger, account, ref["reportId"], ref["publicationId"], generation)
        manifest = report["inputManifest"]
        require(basis == "observed" and manifest.get("observationBasis") == "observed",
                "请使用实际作品的可核对观察")
        target = None
        for item in manifest["inputs"]:
            found = ledger.execute(
                "SELECT body FROM feedback_observation WHERE account=? AND id=?",
                (account, item["observationId"]),
            ).fetchone()
            require(found and checksum(json.loads(found[0])) == item["sha256"], "报告原始输入已变化")
            observation = json.loads(found[0])
            original = Feedback.publication(ledger, account, item["publicationId"])
            require(
                checksum(original) == item["publicationSha256"]
                and observation["publicationId"] == original["publicationId"]
                and original.get("bindingGeneration") == generation
                and original["source"] != "simulation"
                and observation["source"] != "simulation",
                "报告样本身份或来源不一致",
            )
            if item["publicationId"] == ref["publicationId"]:
                target = observation
        definition = manifest["definition"]
        require(
            target and target["value"] is not None and target["evidence"].strip(), "当前作品缺少有凭据的观察值"
        )
        value = str(target["value"]) + definition["unit"]
        if definition["aggregation"] == "pooled_percent":
            require(target["denominatorValue"], "曝光分母缺失或为零，暂不提炼比率经验")
            value = f"{target['value']}/{target['denominatorValue']}（互动次数 / 曝光）"
        reviews, summary = [], ""
        if pub.get("versionId"):
            creative = work_source(db, ledger, account, pub["versionId"], generation)
            require(creative["work"] == pub["workId"], "作品与投递工作不符")
            reviews, summary = rework(ledger, account, creative)
        facts = f"{manifest['windowStart']} 至 {manifest['windowEnd']}，本作品{definition['name']} {value}。"
        if pub.get("versionId") and not pub["sameAsDelivered"]:
            facts += "实发版本有人工修改。"
        if reviews:
            facts += f"审稿返工 {len(reviews)} 次，涉及{summary}。"
        return dict(
            subject="单篇" + definition["name"] + "观察",
            text=facts,
            source="作品反馈与窗口报告",
            purpose="evaluation",
            workId=pub.get("workId"),
            reviewIds=[r["reviewId"] for r in reviews],
            observationId=target["observationId"],
            reportVersion=report["version"],
            eventId=target["eventId"],
            gap=(
                "核查返工较多的部位及复审成本。"
                if reviews
                else "补充同题材、同窗口的可比样本，核对曝光和缺失值。"
            ),
            digest=checksum([account, generation, report, pub, reviews]),
        )


def verify(db, account, ref):
    current = resolve(db, account, ref)
    require(current["digest"] == ref["digest"], "反馈或返工依据已变化，请重新提炼")
    return current


def replacement(db, account, item):
    """Resolve the current source by the old work or exact report series, never by a supplied link."""
    ref = item.get("feedbackRef")
    if not ref or item["bindingGeneration"] != node_memory.generation(db, account):
        return None
    with signals(db) as ledger:
        if "reportId" in ref:
            head = ledger.execute(
                """SELECT latest.id FROM feedback_report old JOIN feedback_report latest
                ON latest.account=old.account AND latest.key=old.key WHERE old.account=? AND old.id=?
                ORDER BY latest.version DESC LIMIT 1""",
                (account, ref["reportId"]),
            ).fetchone()
            if not head:
                return None
            locator = {"publicationId": ref["publicationId"], "reportId": head[0]}
        else:
            head = ledger.execute(
                """SELECT latest.id FROM creative_version old JOIN creative_version latest
                ON latest.account=old.account AND latest.work=old.work WHERE old.account=? AND old.id=?
                ORDER BY latest.number DESC LIMIT 1""",
                (account, ref["versionId"]),
            ).fetchone()
            if not head:
                return None
            locator = {"versionId": head[0]}
    fresh = resolve(db, account, locator)
    if fresh["digest"] == ref["digest"]:
        return None
    return {
        "locator": locator,
        "originalReportId": ref.get("reportId"),
        "originalVersionId": ref.get("versionId"),
        "reportVersion": fresh.get("reportVersion"),
        "digest": fresh["digest"],
    }


def improvement_links(db, account):
    """Stable identifiers only. Neither the old proposal text nor a withdrawn note is copied."""
    linked = {}
    releases = {}
    if db.execute("SELECT 1 FROM directory.sqlite_master WHERE name='package_release'").fetchone():
        for (body,) in db.execute("SELECT body FROM directory.package_release WHERE account=?", (account,)):
            release = json.loads(body)
            releases[release["experimentId"]] = {
                k: release[k] for k in ("releaseId", "state", "candidateVersion")
            }
    with signals(db) as ledger:
        if not ledger.execute("SELECT 1 FROM sqlite_master WHERE name='improvement_proposal'").fetchone():
            return linked
        for row in ledger.execute(
            """SELECT p.id, json_extract(p.body,'$.memoryId') AS memory,
                    json_extract(p.body,'$.memoryRevision') AS revision, e.id AS experiment
                    FROM improvement_proposal p LEFT JOIN improvement_experiment e
                    ON e.account=p.account AND e.proposal=p.id
                    WHERE p.account=? AND json_extract(p.body,'$.memoryId') IS NOT NULL""",
            (account,),
        ):
            linked.setdefault(row["memory"], []).append(
                {
                    "proposalId": row["id"],
                    "revision": row["revision"],
                    "experimentId": row["experiment"],
                    "release": releases.get(row["experiment"]),
                }
            )
    return linked


def status(db, account, ref):
    current = resolve(db, account, ref)
    key = checksum([account, ref, current["digest"]])
    existing = db.execute("SELECT memory FROM node_feedback_source WHERE source=?", (key,)).fetchone()
    saved = None
    if existing:
        item = node_memory.one(db, account, existing[0])
        saved = {k: item[k] for k in ("id", "revision", "status", "end")}
        saved["conditions"] = item.get("conditions", "")
        saved["counterexample"] = item.get("counterexample", "")
        saved["state"] = (
            node_memory.reason(item, item.get("purpose"), datetime.now(timezone.utc).timestamp()) or "已生效"
        )
        if item["status"] == "forgotten":
            current = {"source": "已遗忘", "digest": current["digest"]}
    return {
        **current,
        "bindingGeneration": node_memory.generation(db, account),
        "saved": saved,
        "sourceKey": key,
    }


def routes(router, directory, actor):
    store = NodeContext(directory)

    @router.post("/learning/preview")
    def preview(data: Source, request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        account = actor(request, data.accountId)
        with store.db() as db:
            return status(db, account, data.ref())

    @router.post("/learning")
    def extract(data: Extract, request: Request):
        account = actor(request, data.accountId)
        with store.db() as db:
            ref = data.ref()
            current = status(db, account, ref)
            require(
                current["bindingGeneration"] == data.bindingGeneration
                and current["digest"] == data.sourceDigest,
                "账号或依据已变化，请重新读取",
            )
            command = data.model_dump(mode="json", exclude={"commandId"})
            if data.correctionOf is None and data.correctionRevision is None:
                command.pop("correctionOf")
                command.pop("correctionRevision")
            signature = checksum(command)
            previous = db.execute(
                "SELECT * FROM node_feedback_source WHERE command=? OR source=?",
                (str(data.commandId), current["sourceKey"]),
            ).fetchall()
            if previous:
                require(
                    len(previous) == 1 and previous[0]["signature"] == signature,
                    "操作或来源已登记，请核对原候选",
                )
                return current
            require(data.conditions.strip(), "请说明适用条件")
            start = datetime.now(timezone.utc)
            source = {
                **ref,
                "digest": current["digest"],
                "gap": current["gap"],
                "reviewIds": current["reviewIds"],
            }
            if data.correctionOf or data.correctionRevision:
                require(data.correctionOf and data.correctionRevision, "请指定原经验及修订号")
                original = node_memory.one(db, account, str(data.correctionOf))
                require(original["revision"] == data.correctionRevision, "原经验已变化，请重新核对")
                fresh = replacement(db, account, original)
                require(
                    fresh and fresh["locator"] == ref and fresh["digest"] == current["digest"],
                    "更正来源与原经验不对应，请重新核对",
                )
                source.update(correctionOf=original["id"], correctionRevision=original["revision"])
            if current.get("campaignId"):
                source.update(campaignId=current["campaignId"], workId=current["workId"])
            if current.get("observationId"):
                source.update(observationId=current["observationId"], reportVersion=current["reportVersion"])
            proposal = node_memory.Proposal(
                commandId=data.commandId,
                bindingGeneration=data.bindingGeneration,
                kind="episode",
                purpose=current["purpose"],
                subject=current["subject"],
                text=current["text"],
                source=current["source"],
                evidence=current.get("observationId") or current["reviewIds"][-1],
                conditions=data.conditions,
                exceptions="单篇观察，原因与效果待验证。",
                start=start,
                end=start + timedelta(days=data.days),
            )
            result = node_memory.change(db, account, proposal, feedback=source)
            db.execute(
                "INSERT INTO node_feedback_source VALUES(?,?,?,?)",
                (current["sourceKey"], result["id"], str(data.commandId), signature),
            )
            return status(db, account, ref)
