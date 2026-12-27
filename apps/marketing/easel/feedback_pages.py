"""Bound local connector. Keep producer pages immutable and resume consumers separately."""

import json
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError

from .feedback_observations import (
    Observation,
    checksum,
    now,
    utc,
    latest_observations,
    observation_position,
)
from .manual_deliveries import encoded


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accountId: UUID
    generation: StrictInt
    publicationId: UUID
    hours: Literal[24, 48, 72]
    stream: str = Field(pattern=r"^[0-9a-f]{64}$")
    cursor: StrictInt = Field(ge=1)
    action: Literal["receive", "parse", "merge", "book"]


def tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS feedback_page(
        stream TEXT, cursor INTEGER, body TEXT NOT NULL, parsed TEXT, merged TEXT, booked TEXT,
        received TEXT NOT NULL, parsed_at TEXT, merged_at TEXT, booked_at TEXT,
        PRIMARY KEY(stream,cursor))""")


def anchor(store, db, account, pub):
    row = db.execute(
        "SELECT body FROM feedback_publication_time WHERE account=? AND subject=? ORDER BY revision DESC LIMIT 1",
        (account, store.time_key(pub)),
    ).fetchone()
    return json.loads(row[0])["publishedAt"] if row else pub.get("publishedAt")


def stream_spec(store, db, account, pub, hours):
    start = anchor(store, db, account, pub)
    if not start:
        raise HTTPException(409, "请先登记发表时间")
    begin = datetime.fromisoformat(start)
    return dict(
        accountId=account,
        generation=pub["bindingGeneration"],
        publicationId=pub["publicationId"],
        platform=pub["platform"],
        operationId=pub.get("operationId")
        or pub.get("deliveryId")
        or pub["publicationId"],
        windowStart=utc(begin),
        windowEnd=utc(begin + timedelta(hours=hours)),
    )


def history(db, spec):
    tables(db)
    return [
        dict(
            cursor=r["cursor"],
            received=r["received"],
            parsed=r["parsed_at"],
            merged=r["merged_at"],
            booked=r["booked_at"],
            result=json.loads(r["booked"] or "[]"),
            digest=checksum(json.loads(r["body"])),
        )
        for r in db.execute(
            "SELECT * FROM feedback_page WHERE stream=? ORDER BY cursor",
            (checksum(spec),),
        )
    ]


def receive(directory, db, spec, cursor):
    binding = directory.resolve(spec["accountId"], spec["generation"], "collect")
    if binding.mode != "simulation":
        raise HTTPException(403, "本地分页接收仅限演练绑定")
    key = checksum(spec)
    path = binding.directory / "feedback-pages" / key / f"{cursor}.json"
    try:
        with path.open("rb") as source:
            raw = source.read(1048577)
            if len(raw) > 1048576:
                raise ValueError("page exceeds 1 MiB")
            page = json.loads(raw)
            json.dumps(page, allow_nan=False, ensure_ascii=False).encode()
    except FileNotFoundError:
        raise HTTPException(
            409, f"第 {cursor} 页尚未到达，保留原游标，补齐后再接收"
        ) from None
    except (OSError, ValueError, RecursionError):
        raise HTTPException(422, "本地演练页不可读，请核对文件与大小") from None
    if (
        not isinstance(page, dict)
        or spec["platform"] != binding.platform
        or page.get("subject") != binding.subject
        or page.get("cursor") != cursor
        or page.get("stream") != spec
    ):
        raise HTTPException(409, "来源账号、原操作、页码或窗口不符")
    directory.resolve(spec["accountId"], spec["generation"], "collect")
    prior = db.execute(
        "SELECT body FROM feedback_page WHERE stream=? AND cursor=?", (key, cursor)
    ).fetchone()
    if prior:
        if prior[0] != encoded(page):
            raise HTTPException(409, "同页内容冲突，请从新页追加修订")
        return {"duplicate": True}
    if (
        cursor
        != db.execute(
            "SELECT count(*)+1 FROM feedback_page WHERE stream=?", (key,)
        ).fetchone()[0]
    ):
        raise HTTPException(409, "请按游标顺序补齐漏页")
    db.execute(
        "INSERT INTO feedback_page(stream,cursor,body,received) VALUES(?,?,?,?)",
        (key, cursor, encoded(page), now()),
    )
    return {}


def parse(row, spec):
    records = json.loads(row["body"]).get("records")
    if not isinstance(records, list) or not 1 <= len(records) <= 100:
        raise HTTPException(422, "请核对来源记录数量")
    result = []
    for raw in records:
        try:
            obs = Observation(
                **raw,
                accountId=spec["accountId"],
                source="simulation",
                scope="work",
                publicationId=spec["publicationId"],
                windowStart=spec["windowStart"],
                windowEnd=spec["windowEnd"],
            )
        except (ValidationError, TypeError):
            raise HTTPException(
                422, "来源格式有误，请核对指标、事件及更正依据"
            ) from None
        if obs.observedAt < obs.windowEnd or obs.observedAt > datetime.fromisoformat(
            now()
        ):
            raise HTTPException(422, "须在窗口结束后观察，并核对采集时间")
        result.append(obs.model_dump(mode="json"))
    return result


def advance(store, db, spec, pub, cmd):
    tables(db)
    if cmd.action == "receive":
        return receive(store.directory, db, spec, cmd.cursor)
    key = (checksum(spec), cmd.cursor)
    row = db.execute(
        "SELECT * FROM feedback_page WHERE stream=? AND cursor=?", key
    ).fetchone()
    if not row:
        raise HTTPException(409, "请先接收原页")
    state = {"parse": "parsed", "merge": "merged", "book": "booked"}[cmd.action]
    if row[state]:
        return {"duplicate": True}
    account = spec["accountId"]
    if state == "parsed":
        result = parse(row, spec)
    elif state == "merged" and row["parsed"]:
        latest = latest_observations(db, account)
        unique = {}
        for record in json.loads(row["parsed"]):
            position = observation_position(
                {**record, "deliveryId": pub.get("deliveryId")}, pub["source"]
            )
            old = latest.get(position)
            if position in unique and unique[position] != record:
                raise HTTPException(409, "同页同指标存在冲突，请分开提交修订")
            if (
                old
                and record["eventId"] != old[1]["eventId"]
                and record["supersedes"] != old[1]["eventId"]
            ):
                raise HTTPException(409, "已有人工或平台修订，请核对最新事件")
            unique[position] = record
        result = list(unique.values())
    elif state == "booked" and row["merged"]:
        result = []
        for record in json.loads(row["merged"]):
            outcome = store._observe(
                db,
                account,
                Observation.model_validate(record),
                import_context={
                    "pageReceipt": dict(
                        stream=key[0], cursor=cmd.cursor, received=row["received"]
                    )
                },
            )
            result.append(
                dict(
                    event=record["eventId"],
                    metric=record["metric"],
                    value=record["value"],
                    observationId=outcome["observation"]["observationId"],
                    duplicate=outcome["duplicate"],
                    reportId=(outcome["report"] or {}).get("reportId"),
                )
            )
    else:
        raise HTTPException(409, "请按接收、解析、归并、入账的顺序处理")
    db.execute(
        f"UPDATE feedback_page SET {state}=?,{state}_at=? WHERE stream=? AND cursor=?",
        (encoded(result), now(), *key),
    )
    return {"reportIds": [r["reportId"] for r in result if r.get("reportId")]}


def routes(router, store, actor, verify):
    @router.post("/pages")
    def page(req: Command, request: Request):
        account = actor(request, req.accountId)
        verify(request, account, req.generation)
        with store.db() as db:
            pub = store.publication(db, account, req.publicationId)
            if pub.get("bindingGeneration") != req.generation:
                raise HTTPException(409, "原作品绑定已变更")
            spec = stream_spec(store, db, account, pub, req.hours)
            if req.stream != checksum(spec):
                raise HTTPException(409, "发表时间或原窗口已变更，请重新读取")
            outcome = advance(store, db, spec, pub, req)
            verify(request, account, req.generation)
            return outcome

    @router.get("/pages")
    def inspect(
        request: Request,
        accountId: UUID,
        generation: int,
        publicationId: UUID,
        hours: int,
    ):
        account = actor(request, accountId)
        verify(request, account, generation)
        if hours not in (24, 48, 72):
            raise HTTPException(422, "请选择观察窗口")
        with store.db() as db:
            pub = store.publication(db, account, publicationId)
            if pub.get("bindingGeneration") != generation:
                raise HTTPException(409, "原作品绑定已变更")
            spec = stream_spec(store, db, account, pub, hours)
            pages = history(db, spec)
            frozen = comparisons(db, account, str(publicationId), generation, hours)
            verify(request, account, generation)
            return dict(spec=spec, stream=checksum(spec), pages=pages, frozen=frozen)

    @router.post("/comparison")
    def compare(req: Comparison, request: Request):
        account = actor(request, req.accountId)
        verify(request, account, req.generation)
        with store.db() as db:
            outcome = freeze(store, db, account, req)
            verify(request, account, req.generation)
            return outcome


class Comparison(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    accountId: UUID
    generation: StrictInt
    publicationId: UUID
    other: UUID
    hours: Literal[24, 48, 72]
    basis: Literal["simulation", "observed"]
    hypothesis: str = Field(min_length=1, max_length=240)
    previous: str = Field(default="", pattern=r"^([0-9a-f]{64})?$")


def comparisons(db, account, pid, generation, hours):
    db.execute("""CREATE TABLE IF NOT EXISTS feedback_comparison(
        account TEXT, publication TEXT, generation INTEGER,hours INTEGER, study TEXT,
        revision INTEGER, body TEXT, PRIMARY KEY(study, revision))""")
    return [
        json.loads(row[0])
        for row in db.execute(
            "SELECT body FROM feedback_comparison WHERE account=? AND publication=? AND generation=? AND hours=? ORDER BY rowid DESC",
            (account, pid, generation, hours),
        )
    ]


def freeze(store, db, account, req):
    from .feedback_observations import METRICS

    existing = comparisons(
        db, account, str(req.publicationId), req.generation, req.hours
    )
    latest = latest_observations(db, account)
    groups = []
    subjects = set()
    for group, pid in zip(("甲", "乙"), (req.publicationId, req.other)):
        pub = store.publication(db, account, pid)
        if (
            pub.get("bindingGeneration") != req.generation
            or pub["source"] == "simulation"
            and req.basis != "simulation"
        ):
            raise HTTPException(409, "请核对账号代次与演练口径")
        subject = pub.get("deliveryId") or str(pid)
        if subject in subjects:
            raise HTTPException(409, "两组不能使用同一作品")
        subjects.add(subject)
        spec = stream_spec(store, db, account, pub, req.hours)
        readings = {}
        for metric in ("plays", "saves", "cost_fen", "revenue_fen"):
            key = (
                req.basis,
                "work",
                metric,
                spec["windowStart"],
                spec["windowEnd"],
                subject,
            )
            if key in latest:
                digest, item = latest[key]
                readings[metric] = {
                    **{
                        k: item.get(k)
                        for k in (
                            "value",
                            "eventId",
                            "revision",
                            "missingReason",
                            "observationId",
                        )
                    },
                    "digest": digest,
                }
        groups.append(
            dict(
                group=group,
                spec=spec,
                title=pub["actualTitle"],
                versionId=pub.get("versionId"),
                readings=readings,
            )
        )
    definition = {m: METRICS[m] for m in ("plays", "saves", "cost_fen", "revenue_fen")}
    study = checksum(
        [
            req.model_dump(mode="json", exclude={"previous"}),
            [g["spec"] for g in groups],
            definition,
        ]
    )
    if req.previous and req.previous != study:
        raise HTTPException(409, "原作品集合、定义或发表时刻已变化，请另建比较")
    digest = checksum(groups)
    last = next((r for r in existing if r["study"] == study), None)
    if last and last["digest"] == digest:
        return dict(duplicate=True)
    revision = last["revision"] + 1 if last else 1
    body = dict(
        study=study,
        revision=revision,
        hypothesis=req.hypothesis,
        basis=req.basis,
        groups=groups,
        definition=definition,
        digest=digest,
        at=now(),
    )
    db.execute(
        "INSERT INTO feedback_comparison VALUES(?,?,?,?,?,?,?)",
        (
            account,
            str(req.publicationId),
            req.generation,
            req.hours,
            study,
            revision,
            encoded(body),
        ),
    )
    return {}
