"""Personal attention and bounded, scope-checked reads over the existing task ledgers.

Only the reader's preferences and read receipts are durable here. Titles, task
states and actions always come from a fresh, authorized workbench projection.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
import json
import time

from fastapi import HTTPException

from .operating_model import Scope, digest as digest, task_key as task_key
from .operations_inbox import entries, ledger
from .recovery_fence import running_writer

ACTION = frozenset(("waiting", "failed", "unknown"))
PERIODS = {"immediate": 0, "daily": 86400, "weekly": 604800}
MAX_WATCHES = 120
HISTORY_DAYS = 7





def branches(item, account):
    """Immutable references, never display labels, determine which updates belong together."""
    key = task_key(item)
    yield "task:" + key, "任务", item["title"]
    ctx = item.get("context", {})
    for scope, field, label in (
        ("work", "工作", "工作"), ("campaign", "活动", "活动"), ("flow", "流程", "工作流"),
    ):
        identity = ctx.get(field)
        if not identity and scope == "flow" and item["kind"] in ("flow", "schedule"):
            identity = item.get("reference")
        if identity and "、" not in identity:
            yield scope + ":" + identity, label, ctx.get(field + "名称") or item["title"]
    if account:
        yield "account:" + account, "账号", "当前账号"


def _rank(row):
    if row["status"] == "unknown":
        return 0
    if row["status"] == "failed":
        return 1
    if row["status"] != "waiting":
        return 5
    if row["context"].get("截止") or row["context"].get("优先处理") or "冲突" in row["result"]:
        return 2
    return 3 if row.get("focus") and row["focus"] != "review" else 4


def _stored(root, owner):
    with ledger(root / "accounts.sqlite3", "workspace_watch") as db:
        if db is None:
            return {}
        return {r["subject"]: dict(r) for r in db.execute(
            "SELECT subject,revision,cadence,muted,seen,marked FROM workspace_watch "
            "WHERE owner=? AND enabled=1 ORDER BY touched DESC", (owner,)
        )}


def _summary(rows):
    return digest(sorted((task_key(item), item["changeId"]) for item in rows))


def _read_versions(rows):
    # changeId includes the stable task identity and the complete authorized result.
    # Keep only fingerprints, so a retracted title or a private excerpt is never stored here.
    return json.dumps(sorted(item["changeId"] for item in rows), separators=(",", ":"))


def _unread(rows, seen, marker):
    if not seen.startswith("["):
        # Older readers saved one marker for the entire branch.
        return [] if seen == marker else rows
    versions = set(json.loads(seen))
    return [item for item in rows if item["changeId"] not in versions]


def _matches(row, term):
    if not term:
        return True
    searchable = (
        row["id"], row["title"], row["result"], row["next"], row["at"], row.get("requestId"),
        row.get("operationId"), row.get("reference"), row.get("revision"), row.get("platform"),
        row.get("sourceLabel"), *(row.get("aliases") or []), *row.get("context", {}).values(),
        *row.get("checks", {}).values(),
        *(value for o in row.get("outputs", []) for value in (o.get("id"), o.get("title"))),
        *(value for d in row.get("deliveries", []) for value in d.values()),
    )
    return any(term in str(value).casefold() for value in searchable if value is not None)


def _materialize(web, account):
    base = entries(web, account, include_decisions=True)
    groups = defaultdict(list)
    labels = {}
    for item in base["items"]:
        item["changeId"] = digest(item)
        item["branches"] = []
        for key, kind, name in branches(item, account):
            groups[key].append(item)
            labels.setdefault(key, (kind, name))
            item["branches"].append({"id": key, "kind": kind, "name": name})
    return base, groups, labels


def _apply_watches(groups, labels, watches, now):
    watch_rows = []
    for key, pref in watches.items():
        rows = groups.get(key, [])
        marker = _summary(rows)
        kind, label = labels.get(key, ("记录", "原对象暂不可见"))
        muted = pref["muted"] > now
        unread = _unread(rows, pref["seen"], marker)
        due = pref["marked"] + PERIODS[pref["cadence"]]
        due_rows = [] if muted else [
            item for item in unread if due <= now or item["status"] in ("failed", "unknown")
        ]
        watch_rows.append(dict(
            id=key, name=label, kind=kind, revision=pref["revision"], cadence=pref["cadence"],
            mutedUntil=pref["muted"] if muted else 0, pending=sum(i["status"] in ACTION for i in rows),
            total=len(rows), changed=bool(unread), changedCount=len(unread), alert=bool(due_rows),
            dueCount=len(due_rows), marker=marker, nextDigestAt=due if due > now else None,
        ))
        for item in rows:
            item["followed"] = True
        for item in due_rows:
            item["attentionDue"] = True
    watch_rows.sort(key=lambda r: (not r["alert"], bool(r["mutedUntil"]), not r["pending"]))
    return watch_rows


def notification_counts(web, owner, account):
    """No task titles leave the ledger for a navigation badge. Avoid scans for non-followers."""
    subscriptions = _stored(web.OPERATING_ACCOUNTS.root, owner) if owner else {}
    now = int(time.time())
    if not any(pref["muted"] <= now for pref in subscriptions.values()):
        return dict(following=bool(subscriptions), due=0)
    base, groups, labels = _materialize(web, account)
    _apply_watches(groups, labels, subscriptions, now)
    return dict(following=True, due=sum(bool(item.get("attentionDue")) for item in base["items"]))


def _older_receipt(row, cutoff):
    if row["kind"] != "publication" or row["status"] != "unknown" or not row.get("receiptPending"):
        return False
    try:
        last = datetime.fromisoformat(row["at"])
        return last.tzinfo is not None and last.timestamp() < cutoff
    except (ValueError, TypeError, OverflowError, OSError):
        return False


def _receipt_view(rows, spec, queue, now):
    """Summarize old unresolved submissions, never their business outcome or write barriers."""
    if spec.receipts == "flat" or queue not in ("action", "all") or spec.branch:
        return rows, None, []
    cutoff = now - HISTORY_DAYS * 86400
    if spec.receipts == "group" and (spec.kind or spec.platform or spec.status or spec.query.strip()):
        return rows, None, []
    history, current = [], []
    for row in rows:
        if _older_receipt(row, cutoff):
            history.append(row)
            if row.get("attentionDue") or spec.anchor == task_key(row):
                current.append(row)
        else:
            current.append(row)
    if spec.receipts == "history":
        return history, None, history
    if len(history) < 3 or not current or len(current) == len(rows):
        return rows, None, history
    return current, dict(total=len(history), grouped=len(rows)-len(current), days=HISTORY_DAYS,
                         platforms=dict(Counter(r["platform"] for r in history))), history


def window(web, owner, account, generation, spec):
    """A cursor can only continue the exact authorized baseline it came from.

    Each visible window has one content-derived watermark. A change replaces
    the snapshot rather than applying a partial delta to a different revision.
    """
    now = int(time.time())
    base, groups, labels = _materialize(web, account)
    authority = Scope(account, generation)
    for row in base["items"]:
        row["discussable"] = authority.can_discuss(row)
    watches = _stored(web.OPERATING_ACCOUNTS.root, owner)
    watch_rows = _apply_watches(groups, labels, watches, now)
    term = spec.query.strip().casefold()
    current = base["items"]
    scope = spec.branch
    if scope and scope not in watches:
        scope = ""
    selected = [
        item for item in (groups.get(scope, []) if scope else current)
        if (not spec.kind or item["kind"] == spec.kind)
        and (not spec.platform or item["platform"] == spec.platform)
        and (not spec.status or item["status"] == spec.status)
        and _matches(item, term)
    ]
    selected.sort(key=lambda item: (_rank(item), item["context"].get("截止") or "\uffff",
                                    not item.get("attentionDue"), not item.get("followed")))
    queues = dict(
        all=selected,
        action=[row for row in selected if row["status"] in ACTION],
        active=[row for row in selected if row["status"] in ("queued", "running")],
        done=[row for row in selected if row["status"] == "done"],
        followed=[row for row in selected if row.get("followed")],
    )
    queue = spec.queue if spec.queue != "auto" else ("action" if queues["action"] else "all")
    results = queues[queue]
    updates_only = spec.updatesOnly and queue == "followed"
    notices = [row for row in queues["followed"] if row.get("attentionDue")]
    if updates_only:
        results = notices
    results, history, older = _receipt_view(results, spec, queue, now)
    clues = {}
    if not account:
        for row in older:
            counts_by_id = clues.setdefault(row["platform"], {"withWorkId": 0, "withoutWorkId": 0})
            has_id = row["historyEvidence"]["hasWorkId"]
            counts_by_id["withWorkId" if has_id else "withoutWorkId"] += 1
    due = sum(bool(row.get("attentionDue")) for row in current)
    counts = {key: len(value) for key, value in queues.items()}
    platforms = sorted({row["platform"] for row in current if row["platform"]})
    receipt_platforms = sorted({r["platform"] for r in current
                                if r["platform"] and _older_receipt(r, now - HISTORY_DAYS * 86400)}) if spec.receipts == "history" else []
    watermark = digest([
        owner, account, generation, queue, scope, term, spec.kind, spec.status, spec.platform,
        spec.limit, watch_rows, counts, base["unavailable"], platforms, due, updates_only, spec.receipts, history,
        receipt_platforms, clues,
        [(task_key(item), item["changeId"]) for item in results],
    ])
    offset = 0
    reset = False
    if spec.cursor:
        prefix, _, start = spec.cursor.partition(".")
        if prefix != watermark or not start.isdecimal() or len(start) > 9:
            reset = True
        else:
            offset = int(start)
            if offset >= len(results) or offset % spec.limit:
                reset, offset = True, 0
    match = next((i for i, item in enumerate(results) if task_key(item) == spec.anchor), None)
    if match is not None and (not spec.cursor or reset):
        offset = (match // spec.limit) * spec.limit
    outside = match is None and bool(spec.anchor) and any(task_key(item) == spec.anchor for item in current)
    stamp = digest([watermark, offset, spec.anchor, outside, len(current), base["sources"]])
    if not reset and spec.since == stamp:
        return dict(unchanged=True, watermark=stamp, asOf=now)
    return dict(
        items=results[offset:offset + spec.limit], counts=counts, total=len(current),
        sources=base["sources"], unavailable=base["unavailable"], platforms=platforms, receiptPlatforms=receipt_platforms,
        receiptClues=clues,
        branch=scope, queue=queue, follows=watch_rows, offset=offset, limit=spec.limit,
        due=due, updatesOnly=updates_only, matchingUpdates=len(notices), resultCount=len(results), olderReceipts=history,
        previous=f"{watermark}.{offset-spec.limit}" if offset else "",
        cursor=f"{watermark}.{offset}" if offset else "",
        next=f"{watermark}.{offset+spec.limit}" if offset + spec.limit < len(results) else "",
        reset=reset, outside=outside, asOf=now, watermark=stamp, unchanged=False,
    )


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS workspace_watch(
      owner TEXT NOT NULL, subject TEXT NOT NULL, revision INTEGER NOT NULL, enabled INTEGER NOT NULL,
      cadence TEXT NOT NULL, muted INTEGER NOT NULL, marked INTEGER NOT NULL, touched INTEGER NOT NULL,
      seen TEXT NOT NULL, PRIMARY KEY(owner,subject))""")
    db.execute("""CREATE TABLE IF NOT EXISTS workspace_watch_command(
      owner TEXT NOT NULL, request TEXT NOT NULL, digest TEXT NOT NULL, result TEXT NOT NULL,
      PRIMARY KEY(owner,request))""")


def change(web, owner, account, command, guard):
    """An explicit update acts on attention only, never on job state or dispatch."""
    directory = web.OPERATING_ACCOUNTS
    fingerprint = digest(command.model_dump(mode="json"))
    key = command.subject
    rid = str(command.requestId)
    now = int(time.time())
    _, groups, _ = _materialize(web, account)
    guard()
    with running_writer(directory.root), directory.db() as db:
        db.execute("BEGIN IMMEDIATE")
        _schema(db)
        prior = db.execute("SELECT digest,result FROM workspace_watch_command WHERE owner=? AND request=?",
                           (owner, rid)).fetchone()
        if prior:
            if prior["digest"] != fingerprint:
                raise HTTPException(409, "请求编号已用于其他关注操作")
            return json.loads(prior["result"])
        row = db.execute("SELECT * FROM workspace_watch WHERE owner=? AND subject=?", (owner, key)).fetchone()
        live = bool(row and row["enabled"])
        if (row["revision"] if live else 0) != command.revision or (command.action == "follow") == live:
            raise HTTPException(409, "关注设置已变化，请刷新后再试")
        if command.action != "remove" and key not in groups:
            raise HTTPException(409, "原对象已变化或不可见，请重新核对")
        if command.action == "follow":
            count = db.execute("SELECT count(*) FROM workspace_watch WHERE owner=? AND enabled=1", (owner,)).fetchone()[0]
            if count >= MAX_WATCHES:
                raise HTTPException(409, "当前关注已达上限，请先整理已结束的事项")
        current_rows = groups.get(key, [])
        current = _summary(current_rows)
        if command.action == "read" and current != command.marker:
            raise HTTPException(409, "有新变化，请先查看最新摘要")
        rev = (row["revision"] if row else 0) + 1
        cadence = command.cadence if command.action == "cadence" else row["cadence"] if live else "immediate"
        enabled = command.action != "remove"
        muted = row["muted"] if live else 0
        if command.action == "snooze":
            muted = now + command.seconds
        elif command.action in ("resume", "remove"):
            muted = 0
        seen = command.action in ("read", "follow")
        db.execute(
            "INSERT OR REPLACE INTO workspace_watch VALUES(?,?,?,?,?,?,?,?,?)",
            (owner, key, rev, int(enabled), cadence, muted, now if seen else row["marked"], now,
             _read_versions(current_rows) if seen else row["seen"] if enabled else "[]"),
        )
        result = dict(requestId=rid, subject=key, revision=rev, enabled=enabled)
        db.execute("INSERT INTO workspace_watch_command VALUES(?,?,?,?)",
                   (owner, rid, fingerprint, json.dumps(result)))
        return result
