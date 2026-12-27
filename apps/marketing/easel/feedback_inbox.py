"""Durable handoff for verified local producers. HTTP clients may select receipts, never supply events."""

from datetime import datetime
import json
import sqlite3
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from .feedback_observations import checksum, now, utc
from .manual_deliveries import encoded


POINTS = {
    "followers": ("账号粉丝数", "人"),
    "likes": ("账号获赞数", "次"),
    "posts": ("账号作品数", "件"),
}
DEFINITIONS = {
    "point_" + field: dict(
        name=label,
        unit=unit,
        denominator="单个账号时点",
        aggregation="point",
        version=1,
    )
    for field, (label, unit) in POINTS.items()
}


class Process(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    accountId: UUID
    bindingGeneration: StrictInt = Field(ge=0)
    receiptId: UUID
    correction: str = Field(default="", pattern="^([0-9a-f]{64})?$")
    reason: str = Field(default="", max_length=500)


class Point(BaseModel):
    """This model is internal only. Interval import cannot manufacture a collector reading."""

    accountId: str
    metric: str
    value: StrictInt
    eventId: str
    observedAt: datetime
    sourceReceivedAt: datetime
    windowStart: datetime
    windowEnd: datetime
    source: str
    evidence: str
    revision: int
    supersedes: str
    reason: str
    scope: str = "account"
    denominatorValue: None = None
    publicationId: None = None
    externalRef: str = ""


def tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS feedback_inbox(
        id TEXT PRIMARY KEY,account TEXT NOT NULL,generation INTEGER NOT NULL,producer TEXT NOT NULL,
        event TEXT NOT NULL,received TEXT NOT NULL,body TEXT NOT NULL,digest TEXT NOT NULL,
        status TEXT NOT NULL,attempt INTEGER NOT NULL,result TEXT NOT NULL,
        UNIQUE(account,generation,producer,event))""")
    db.execute("""CREATE TABLE IF NOT EXISTS feedback_inbox_attempt(
        receipt TEXT REFERENCES feedback_inbox(id),seq INTEGER,at TEXT NOT NULL,status TEXT NOT NULL,
        detail TEXT NOT NULL,PRIMARY KEY(receipt,seq))""")


def receive(db, account, generation, producer, event, data):
    tables(db)
    body = {
        "schema": 1,
        "accountId": account,
        "bindingGeneration": generation,
        "producer": producer,
        "sourceEventId": event,
        "payload": data,
    }
    digest = checksum(body)
    prior = db.execute(
        "SELECT id,digest FROM feedback_inbox WHERE account=? AND generation=? AND producer=? AND event=?",
        (account, generation, producer, event),
    ).fetchone()
    if prior:
        if prior["digest"] != digest:
            raise HTTPException(409, "同一来源事件已接收不同内容，请核查原始凭据")
        return prior["id"]
    identifier = str(uuid4())
    db.execute(
        "INSERT INTO feedback_inbox VALUES(?,?,?,?,?,?,?,?,'pending',0,'{}')",
        (
            identifier,
            account,
            generation,
            producer,
            event,
            now(),
            encoded(body),
            digest,
        ),
    )
    return identifier


def receive_stats(db, binding, snap):
    if (str(snap.accountId), snap.bindingGeneration, snap.platform, snap.subject) != (
        binding.account_id,
        binding.generation,
        binding.platform,
        binding.subject,
    ):
        raise HTTPException(409, "读数与本次绑定不匹配，未接收")
    if snap.observedAt > datetime.fromisoformat(now()) or all(
        getattr(snap, field) is None for field in POINTS
    ):
        raise HTTPException(422, "请核对采集时点及有效读数")
    return receive(
        db,
        binding.account_id,
        binding.generation,
        "account-statistics",
        snap.observationId,
        {**snap.model_dump(mode="json"), "mode": binding.mode},
    )


def policy(db, account):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='package_head'"
    ).fetchone():
        return {}
    row = db.execute(
        """SELECT h.active, v.body FROM package_head h JOIN package_version v
                       ON v.account=h.account AND v.version=h.active WHERE h.account=?""",
        (account,),
    ).fetchone()
    if not row:
        return {}
    fields = json.loads(row["body"])
    return {
        "version": row["active"],
        **{k: fields.get(k, "") for k in ("feedbackMode", "measurement", "reconcile")},
    }


def listing(directory, account, generation):
    with directory.db() as db:
        db.execute("BEGIN")
        settings = policy(db, account)
        settings["activeRead"] = settings.get("feedbackMode") in (
            "主动读取",
            "事件接收与主动对账",
        )
        results = []
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='feedback_inbox'"
        ).fetchone():
            attempts = {}
            for entry in db.execute(
                """
                SELECT a.receipt,a.seq,a.at,a.status,json_extract(a.detail,'$.error') error
                FROM feedback_inbox_attempt a JOIN feedback_inbox i ON i.id=a.receipt
                WHERE i.account=? AND i.generation=? ORDER BY a.seq DESC""",
                (account, generation),
            ):
                attempts.setdefault(entry["receipt"], []).append(dict(entry))
            for row in db.execute(
                "SELECT * FROM feedback_inbox WHERE account=? AND generation=? ORDER BY rowid DESC",
                (account, generation),
            ):
                body = json.loads(row["body"])
                data = body["payload"]
                results.append(
                    dict(
                        receiptId=row["id"],
                        producer=row["producer"],
                        sourceEventId=row["event"],
                        receivedAt=row["received"],
                        observedAt=data["observedAt"],
                        eventTime=None,
                        responseDigest=row["digest"],
                        schema=body["schema"],
                        status=row["status"],
                        attempt=row["attempt"],
                        history=attempts.get(row["id"], []),
                        result=json.loads(row["result"]),
                        simulation=data.get("mode") == "simulation",
                        platform=data["platform"],
                        counts={k: data.get(k) for k in POINTS}
                        if row["producer"] == "account-statistics"
                        else None,
                    )
                )
        return dict(
            accountId=account,
            bindingGeneration=generation,
            policy=settings,
            items=results,
        )


def receipt(directory, account, generation, key):
    with directory.db() as db:
        tables(db)
        row = db.execute(
            "SELECT * FROM feedback_inbox WHERE account=? AND generation=? AND id=?",
            (account, generation, key),
        ).fetchone()
        if not row:
            raise HTTPException(404, "本账号当前绑定下没有该接收记录")
        return dict(row)


def settle(directory, row, state, result):
    with directory.db() as db:
        db.execute("BEGIN IMMEDIATE")
        updated = db.execute(
            """UPDATE feedback_inbox SET status=?,result=?,attempt=attempt+1
            WHERE id=? AND digest=? AND attempt=? AND status!='done'""",
            (state, encoded(result), row["id"], row["digest"], row["attempt"]),
        )
        if updated.rowcount:
            db.execute(
                "INSERT INTO feedback_inbox_attempt VALUES(?,?,?,?,?)",
                (row["id"], row["attempt"] + 1, now(), state, encoded(result)),
            )


def normalize(store, row, payload, req, verify):
    account, generation = row["account"], row["generation"]
    binding = store.directory.resolve(account, generation, "collect")
    if (binding.platform, binding.subject, binding.mode) != (
        payload["platform"],
        payload["subject"],
        payload["mode"],
    ):
        raise HTTPException(409, "绑定主体已变化，请查回原采集凭据")
    # Only an already committed evidence row may enter normalization.
    with store.directory.db() as original:
        saved = original.execute(
            "SELECT body FROM account_stat_sample WHERE account=? AND generation=? AND event=?",
            (account, generation, row["event"]),
        ).fetchone()
        if not saved or checksum(
            {**json.loads(saved["body"]), "mode": binding.mode}
        ) != checksum(payload):
            raise HTTPException(409, "原采集记录缺失或与接收摘要不一致")
    source = "simulation" if binding.mode == "simulation" else "platform"
    moment = datetime.fromisoformat(payload["observedAt"])
    with store.db() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS feedback_normalization(
           receipt TEXT PRIMARY KEY,account TEXT NOT NULL,digest TEXT NOT NULL,result TEXT NOT NULL)""")
        prior = db.execute(
            "SELECT * FROM feedback_normalization WHERE receipt=?", (row["id"],)
        ).fetchone()
        if prior:
            if prior["account"] != account or prior["digest"] != row["digest"]:
                raise HTTPException(409, "归属或来源内容已变化")
            return json.loads(prior["result"])
        readings, conflicts = [], []
        for field in POINTS:
            if payload[field] is None:
                continue
            metric = "point_" + field
            latest = db.execute(
                """SELECT body FROM feedback_observation WHERE account=?
              AND json_extract(body,'$.collector.bindingGeneration')=? AND json_extract(body,'$.source')=?
              AND json_extract(body,'$.metric')=? AND json_extract(body,'$.observedAt')=?
              ORDER BY revision DESC LIMIT 1""",
                (account, generation, source, metric, utc(moment)),
            ).fetchone()
            old = json.loads(latest["body"]) if latest else None
            if old and old["value"] != payload[field]:
                conflicts.append(
                    dict(
                        metric=metric,
                        before=old["value"],
                        after=payload[field],
                        event=old["eventId"],
                    )
                )
            readings.append((field, metric, old))
        if not readings:
            raise HTTPException(409, "此版来源没有可处理的指标")
        if conflicts:
            expected = checksum([row["digest"], conflicts])
            if req.correction != expected or not req.reason:
                return dict(conflicts=conflicts, correction=expected)
        elif req.correction:
            raise HTTPException(409, "原观察已变化，请重新核对")
        output = {
            "observations": [],
            "reportIds": [],
            "missing": [k for k in POINTS if payload[k] is None],
            "missingReason": "采集源未提供此项账号总量",
            "normalizerVersion": 1,
        }
        for field, metric, old in readings:
            if old and old["value"] == payload[field]:
                output["observations"].append(old["observationId"])
                report = db.execute(
                    "SELECT id FROM feedback_report WHERE account=? AND key=("
                    "SELECT report_key FROM feedback_observation WHERE account=? AND id=?) "
                    "ORDER BY version DESC LIMIT 1",
                    (account, account, old["observationId"]),
                ).fetchone()
                if report:
                    output["reportIds"].append(report["id"])
                continue
            point = Point(
                accountId=account,
                metric=metric,
                value=payload[field],
                eventId=f"stat:{row['id']}:{field}",
                source=source,
                observedAt=moment,
                sourceReceivedAt=datetime.fromisoformat(row["received"]),
                windowStart=moment,
                windowEnd=moment,
                evidence=("本地演练" if source == "simulation" else "平台本人统计")
                + " · "
                + row["event"],
                revision=old["revision"] + 1 if old else 1,
                supersedes=old["eventId"] if old else "",
                reason=req.reason if old else "",
            )
            result = store._observe(
                db,
                account,
                point,
                import_context={
                    "collector": dict(
                        receiptId=row["id"],
                        bindingGeneration=generation,
                        sourceEventId=row["event"],
                        producer=row["producer"],
                        responseDigest=row["digest"],
                        schema=1,
                        kind="point",
                    )
                },
            )
            output["observations"].append(result["observation"]["observationId"])
            if result["report"]:
                output["reportIds"].append(result["report"]["reportId"])
        verify()
        if store.directory.resolve(account, generation, "collect") != binding:
            raise HTTPException(409, "处理期间原授权已变化")
        db.execute(
            "INSERT INTO feedback_normalization VALUES(?,?,?,?)",
            (row["id"], account, row["digest"], encoded(output)),
        )
        return output


def process(store, req, verify, verified_operation):
    account, key = str(req.accountId), str(req.receiptId)
    verify()
    row = receipt(store.directory, account, req.bindingGeneration, key)
    try:
        body = json.loads(row["body"])
        if (
            checksum(body) != row["digest"]
            or body["schema"] != 1
            or (
                body["producer"],
                body["accountId"],
                body["bindingGeneration"],
                body["sourceEventId"],
            )
            != (row["producer"], account, req.bindingGeneration, row["event"])
        ):
            raise HTTPException(409, "原事件摘要、版本或归属不一致")
        if row["status"] == "done":
            return {**json.loads(row["result"]), "duplicate": True}
        if row["producer"] == "account-statistics":
            result = normalize(store, row, body["payload"], req, verify)
        elif row["producer"] == "publication-receipt" and verified_operation:
            original = verified_operation(account, row["event"])
            if checksum(original) != checksum(body["payload"]):
                raise HTTPException(409, "原发表回执已变化，请核对后再处理")
            verify()
            pub = store.publish_operation(account, original)
            result = {"publicationId": pub["publicationId"]}
        else:
            raise HTTPException(409, "原事件处理器不可用")
    except (HTTPException, sqlite3.Error, KeyError, ValueError, TypeError) as error:
        message = (
            str(error.detail)
            if isinstance(error, HTTPException)
            else "反馈处理失败，请检查原凭据和本地账本"
        )
        settle(store.directory, row, "failed", {"error": message})
        raise HTTPException(409, message) from None
    settle(
        store.directory, row, "conflict" if "conflicts" in result else "done", result
    )
    verify()
    return result
