"""Account-scoped community samples and explicit research handoff to the signal ledger."""

from datetime import date, datetime
import json
from uuid import uuid4

from fastapi import HTTPException

from .feedback_observations import Feedback, checksum, encoded, now
from .marketing_signals import stored_signal_revision


def scope(pub, account, generation):
    if pub.get("bindingGeneration") not in (None, generation):
        raise HTTPException(409, "作品原绑定已变化，仅可查阅历史评论")
    return dict(account=account, generation=generation, source=pub["source"])


def comment_day(value):
    # Keep the calendar date as given at the source. Never replace a missing date with import time.
    try:
        return datetime.fromisoformat(value).date().isoformat()
    except ValueError:
        return ""


def samples(db, owner):
    account = owner["account"]
    batches = {}
    for bid, pid, raw in db.execute(
        """SELECT id,pub,body FROM community_batch
           WHERE json_extract(body,'$.accountId')=? AND json_extract(body,'$.bindingGeneration')=?""",
        (account, owner["generation"]),
    ):
        info = json.loads(raw)
        info.pop("sampleIds", None)
        batches.setdefault(pid, {})[bid] = info
    for pid, imports in batches.items():
        pub = Feedback.publication(db, account, pid)
        yield from publication_samples(db, owner, pub, imports)


def publication_samples(db, owner, pub, imports):
    pid = pub["publicationId"]
    if pub["source"] != owner["source"] or pub.get("bindingGeneration") not in (
        None,
        owner["generation"],
    ):
        return
    for (raw,) in db.execute("SELECT body FROM community_sample WHERE pub=?", (pid,)):
        item = json.loads(raw)
        if item["status"] == "withdrawn":
            continue
        info = imports.get(item["batch"])
        if not info:
            continue
        yield dict(
            publicationId=pid,
            workId=pub.get("workId"),
            title=pub["actualTitle"],
            link=pub["workLink"],
            day=comment_day(item["time"]),
            **{
                key: item[key]
                for key in (
                    "id",
                    "topic",
                    "text",
                    "time",
                    "author",
                    "external",
                    "quote",
                    "parent",
                    "counterexample",
                    "batch",
                )
            },
            **{
                key: info[key]
                for key in ("question", "coverage", "missingText", "duplicates", "received")
            },
        )


def counts(rows):
    """Publication snapshots are observations, not necessarily independent creative works."""
    publications = {s["publicationId"]: s.get("workId") for s in rows}
    return dict(
        publications=len(publications),
        works=len({work for work in publications.values() if work}),
        unknownWorks=sum(not work for work in publications.values()),
    )


def partition(owner, rows, start, end):
    if start and end and start > end:
        raise HTTPException(422, "请核对评论起止日期")
    groups = {}
    for row in rows:
        if (start or end) and (
            not row["day"] or start and row["day"] < start or end and row["day"] > end
        ):
            continue
        filters = dict(**owner, topic=row["topic"], question=row["question"], start=start, end=end)
        key = checksum(filters)
        group = groups.setdefault(key, dict(id=key, filters=filters, samples=[]))
        group["samples"].append(row)
    for group in groups.values():
        group["samples"].sort(key=lambda s: (s["day"], s["id"]), reverse=True)
        group["digest"] = checksum(group["samples"])
        group["counts"] = counts(group["samples"])
    return groups


def signals(db, owner):
    for sid, key, version, raw in db.execute(
        """SELECT s.id,s.key,r.ordinal,r.payload FROM signal s
           JOIN signal_owner o ON s.id=o.signal JOIN revision r ON s.id=r.signal
           WHERE o.account=? AND o.generation=? AND s.source='feedback' AND s.key LIKE 'community:group:%'
           AND r.ordinal=(SELECT MAX(ordinal) FROM revision WHERE signal=s.id)""",
        (owner["account"], owner["generation"]),
    ):
        payload = json.loads(raw)
        group = payload["communityGroup"]
        if all(group["filters"].get(k) == v for k, v in owner.items()):
            yield dict(
                signal=sid,
                key=key,
                version=version,
                group=group,
                actor=payload["actor"],
                reason=payload["reason"],
            )


def view(db, owner, start: date | None, end: date | None):
    start, end = str(start or ""), str(end or "")
    rows = list(samples(db, owner))
    groups = partition(owner, rows, start, end)
    history = []
    saved_ranges = []
    for record in signals(db, owner):
        saved = record["group"]
        filters = saved["filters"]
        receipt = {k: record[k] for k in ("signal", "version", "actor", "reason")}
        if (filters["start"], filters["end"]) != (start, end):
            saved_ranges.append(dict(**receipt, id=saved["id"], **filters))
            continue
        group = groups.get(saved["id"])
        if group:
            group.update(receipt, current=saved["digest"] == group["digest"])
        else:
            history.append(dict(**receipt, topic=filters["topic"], question=filters["question"]))
    return dict(
        **owner,
        missingDates=sum(not row["day"] for row in rows),
        history=history,
        savedRanges=saved_ranges,
        groups=sorted(groups.values(), key=lambda g: -len(g["samples"])),
    )


def revise(db, record, group, actor, reason):
    version = record["version"] + 1
    sid = record["signal"]
    rows = group["samples"]
    filters = group["filters"]
    simulation = filters["source"] == "simulation"
    total = group["counts"] = counts(rows)
    contrary = [s["text"] for s in rows if s["counterexample"]]
    summary = (
        f"{total['publications']} 条发表记录 · 已确认 {total['works']} 部独立原作 · "
        f"{total['unknownWorks']} 条原作待核 · {len(rows)} 条有效评论 · {len(contrary)} 条反例"
    )
    evidence = [
        f"{s['title']} · {s['time'] or '时间未提供'} · {s['text']}"
        for s in rows
        if not s["counterexample"]
    ]
    payload = stored_signal_revision(
        dict(
            source="feedback",
            key=record["key"],
            revision=version,
            observed=None,
            withdrawn=not rows,
            simulation=simulation,
            purpose="research",
            actor=actor,
            reason=reason,
            communityGroup=group,
            sourceDescription=("演练 · " if simulation else "") + "社区话题 · " + filters["topic"],
            evidence="\n".join([filters["question"], summary, *evidence[:3]])
            if rows
            else "样本已全部退出，停止引用",
            counterexample="\n".join(contrary[:3]),
            gap="仅限已导入评论，覆盖与缺失见各作品批次",
        )
    )
    db.execute("INSERT INTO revision VALUES(?,?,?,?)", (sid, version, encoded(payload), now()))
    if not rows:
        db.execute("UPDATE opportunity SET state='closed' WHERE signal=?", (sid,))
    return dict(signal=sid, version=version, replayed=False)


def research(db, owner, req):
    groups = partition(owner, samples(db, owner), str(req.start or ""), str(req.end or ""))
    group = groups.get(req.groupId)
    if not group or group["digest"] != req.digest:
        raise HTTPException(409, "话题样本已变化，请刷新后核对原话和反例")
    record = next((r for r in signals(db, owner) if r["group"]["id"] == req.groupId), None)
    if record and record["group"]["digest"] == group["digest"]:
        return dict(signal=record["signal"], version=record["version"], replayed=True)
    if not record:
        sid = str(uuid4())
        key = "community:group:" + group["id"]
        db.execute("INSERT INTO signal VALUES(?,?,?,NULL,NULL,?)", (sid, "feedback", key, str(uuid4())))
        db.execute(
            "INSERT INTO signal_owner VALUES(?,?,?)", (sid, owner["account"], owner["generation"])
        )
        record = dict(signal=sid, key=key, version=0)
    return revise(db, record, group, req.actor, req.reason)


def adjust(db, owner, item, req):
    """Only revise already selected samples. New comments need an explicit editorial decision."""
    for record in list(signals(db, owner)):
        group = record["group"]
        rows = group["samples"]
        sample = next((s for s in rows if s["id"] == item["id"]), None)
        if not sample:
            continue
        if item["status"] == "withdrawn" or item["topic"] != group["filters"]["topic"]:
            rows.remove(sample)
        else:
            sample.update(text=item["text"], counterexample=item["counterexample"])
        signature = checksum(rows)
        if signature != group["digest"]:
            group["digest"] = signature
            revise(db, record, group, req.actor, req.reason)
