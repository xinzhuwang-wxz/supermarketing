"""Local provider readback and single-comment replies in disposable fixture instances."""

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .manual_deliveries import Deliveries, specific_work_link


def enabled(directory):
    home = Path.home().resolve()
    marker = home / ".channel-rehearsal"
    return (
        os.getenv("SUPERMARKETING_RUN_FIXTURES") == "1"
        and marker.is_file()
        and not marker.is_symlink()
        and directory.root.resolve() == home / "operations"
        and all(
            os.getenv("SUPERMARKETING_" + name.upper() + "_DIR") == str(home / name)
            and (home / name).resolve() == home / name
            for name in ("operations", "outputs", "runtime")
        )
    )


def check_identity(identity):
    try:
        source = identity.directory / "rehearsal.json"
        if source.is_symlink() or source.stat().st_size > 65536:
            raise ValueError
        sample = json.loads(source.read_text())
        if not isinstance(sample, dict) or any(
            sample.get(name) != value
            for name, value in {
                "accountId": identity.account_id,
                "generation": identity.generation,
                "platform": identity.platform,
                "subject": identity.subject,
                "mode": "simulation",
                "credential": "invalid-fixture-" + identity.account_id,
            }.items()
        ):
            raise ValueError
    except (OSError, ValueError):
        raise HTTPException(409, "演练凭据与当前账号、平台或代次不符") from None
    return sample


class Observation(BaseModel):
    comment: str = Field(min_length=1, max_length=500)
    metrics: dict[str, int | None] = Field(min_length=1, max_length=40)
    window: tuple[datetime, datetime]


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    commentId: str
    text: str = Field(min_length=1, max_length=500)
    approvedVersion: str = Field(pattern="^[0-9a-f]{64}$")


def digest(value):
    return sha256(value.encode()).hexdigest()


def publication_evidence(store, sample, row, delivery, window_start):
    """Keep the provider acceptance intact. Only an independent, scoped read proves publication."""
    operation = row["operationId"]
    with store.channel.db() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS rehearsal_publication(
                     operation TEXT PRIMARY KEY, evidence TEXT NOT NULL)""")
        previous = db.execute(
            "SELECT evidence FROM rehearsal_publication WHERE operation=?", (operation,)
        ).fetchone()
        proof = sample.get("publication")
        if previous:
            saved = json.loads(previous[0])
            if proof is None or proof == "pending":
                proof = saved
            elif proof != saved:
                raise HTTPException(409, "公开回执与原记录冲突，请核对原操作")
        if proof is None and "publication" not in sample:
            # Preserve independent, legacy handoff samples. A platform edit requires a final readback.
            if row["state"] == "accepted" and delivery and any(
                event.get("platformChanges") for event in delivery["events"]
            ):
                return {}
            return None
        if row["state"] != "accepted" or row["action"] != "submit" or row["mode"] != "simulation":
            raise HTTPException(409, "只有原模拟受理操作可核查后续公开")
        if proof == "pending":
            return {}
        expected = {
            "operationId": operation, "requestId": row["requestId"], "mode": "simulation",
            "channelReceiptId": row["receipt"]["channelReceiptId"], "effect": "published",
            "reviewId": row["reviewId"], "workLink": sample.get("workLink"),
            "versionId": row["versionId"], "accountId": row["accountId"], "generation": row["generation"],
            "subject": row["subject"], "platform": row["platform"],
        }
        if (not delivery or not isinstance(proof, dict) or type(proof.get("generation")) is not int
                or any(proof.get(k) != v for k, v in expected.items())
                or proof.get("deliveryId") != delivery["deliveryId"]
                or specific_work_link(row["platform"], delivery["workLink"]) != proof["workLink"]):
            raise HTTPException(409, "公开回执与原请求、版本或交接链接不符")
        original = next((f["sha256"] for f in delivery["files"] if f["key"] == "body"), None)
        if (not original or proof.get("originalSha256") != original
                or not isinstance(proof.get("finalBody"), str) or not proof["finalBody"].strip()
                or set(proof) != {*expected, "deliveryId", "publishedAt", "changes", "originalSha256", "finalBody"}):
            raise HTTPException(409, "平台最终稿或原文摘要不符")
        changes = [e["platformChanges"] for e in delivery["events"] if e.get("platformChanges")]
        if (not changes or proof.get("changes") not in changes
                or not previous and proof["changes"] != changes[-1]):
            raise HTTPException(409, "请先核对实际平台改动和原交接记录")
        try:
            published = datetime.fromisoformat(proof["publishedAt"])
            accepted = datetime.fromisoformat(next(d["at"] for d in row["decisions"] if d["kind"] == "recorded"))
            if not accepted <= published <= window_start:
                raise ValueError
        except (KeyError, TypeError, ValueError, StopIteration):
            raise HTTPException(409, "请核对受理、公开和反馈窗口的先后顺序") from None
        if not previous:
            db.execute("INSERT INTO rehearsal_publication VALUES(?,?)", (operation, json.dumps(proof)))
        return {**proof, "finalSha256": digest(proof["finalBody"])}


def read_work(store, account, key, reply=None):
    if not enabled(store.directory):
        raise HTTPException(404, "未启用隔离演练")
    with store.db() as db:
        entry = store.entry(db, key, account)
        row = store.view(db, entry)
    if row["mode"] != "simulation" or row["state"] not in {
        "accepted",
        "published",
        "draft",
    }:
        raise HTTPException(409, "请先完成离线排期或核查原操作")
    identity = store.directory.resolve(account, row["generation"], "collect")
    if (
        identity.mode != "simulation"
        or identity.subject != entry["subject"]
        or identity.platform != entry["platform"]
    ):
        raise HTTPException(403, "当前模拟身份与原操作不符")
    sample = check_identity(identity)
    try:
        observation = Observation.model_validate(sample)
        start, end = observation.window
        if not (
            start.tzinfo and end.tzinfo and start < end <= store.clock()
        ):
            raise ValueError
    except ValueError:
        raise HTTPException(409, "演练反馈的指标、评论或时间窗无效") from None
    scope = {
        "accountId": account,
        "generation": identity.generation,
        "platform": identity.platform,
        "subject": identity.subject,
        "versionId": row["versionId"],
        "workId": row["workId"],
    }
    if any(sample.get(k) != v for k, v in scope.items()):
        raise HTTPException(409, "样本与本号、代次或原版本不符")
    receipt = store.channel.read(row["operationId"])
    if not receipt or receipt != row["receipt"]:
        raise HTTPException(409, "模拟渠道未找到相同的原回执")
    with store.channel.db() as db:
        count = db.execute(
            "SELECT COUNT(*) FROM submissions WHERE operation=?", (row["operationId"],)
        ).fetchone()[0]
    result = {
        **scope,
        "mode": "simulation",
        "submissions": count,
        "receipt": receipt,
        "draftId": receipt["channelReceiptId"] if row["state"] == "draft" else None,
        "publishedByOperation": int(row["state"] == "published"),
    }
    # An accepted post or saved draft is never promoted to a publication.
    # Only use a separately handed-off and explicitly simulated work for engagement.
    delivery = next(
        (
            d
            for d in Deliveries(store.directory).list(account, row["workId"])
            if d["simulation"]
            and d["archiveServedAt"]
            and d["handoffState"] == "handed_off"
            and d["bindingGeneration"] == identity.generation
            and d["subjectAtExport"] == identity.subject
            and d["versionId"] == row["versionId"]
            and d["reviewId"] == row["reviewId"]
            and d["workLink"] == sample.get("workLink")
            and d["workLink"]
        ),
        None,
    )
    proof = publication_evidence(store, sample, row, delivery, start)
    if proof is not None:
        if not proof:
            if reply:
                raise HTTPException(409, "公开待核对，暂不能回复")
            return {**result, "publicationPending": True}
        result.update(publication=proof, publishedByOperation=1)
    if not delivery:
        if reply:
            raise HTTPException(409, "请核对原交付与演练链接")
        return result
    comment = "sim-" + digest(delivery["deliveryId"] + sample["workLink"])[:20]
    result.update(
        deliveryId=delivery["deliveryId"],
        workLink=delivery["workLink"],
        source="simulation",
        observationBasis="publication" if proof else "manual",
        commentId=comment,
        comment=sample["comment"],
        metrics=observation.metrics,
        window=sample["window"],
    )
    if reply:
        if (
            not reply.text.strip()
            or reply.commentId != comment
            or digest(reply.text) != reply.approvedVersion
        ):
            raise HTTPException(409, "评论或回复版本已变化，请重新确认")
        if store.directory.resolve(account, identity.generation, "publish") != identity:
            raise HTTPException(403, "当前演练写权已变化")
        store.authority.require_new(account, row.get("authorityEpoch", 0))
    with store.channel.db() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS rehearsal_reply(comment TEXT PRIMARY KEY, body TEXT NOT NULL)"
        )
        if reply:
            payload = {
                **reply.model_dump(),
                "receiptId": "sim-reply-" + uuid4().hex,
                "at": datetime.now(timezone.utc).isoformat(),
                "mode": "simulation",
            }
            db.execute(
                "INSERT OR IGNORE INTO rehearsal_reply VALUES (?,?)",
                (comment, json.dumps(payload, ensure_ascii=False)),
            )
        saved = db.execute(
            "SELECT body FROM rehearsal_reply WHERE comment=?", (comment,)
        ).fetchone()
        result["reply"] = json.loads(saved[0]) if saved else None
        if reply and result["reply"]["text"] != reply.text:
            raise HTTPException(409, "原评论已有回复，请查阅原回执")
    return result


def register(router, store, owner):
    @router.get("/{key}/rehearsal")
    def read(key: str, request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return read_work(store, owner(request), key)

    @router.post("/{key}/rehearsal")
    def reply_once(key: str, request: Request, body: Reply):
        return read_work(store, owner(request), key, body)
