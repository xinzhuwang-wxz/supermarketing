"""Keep calendar suppressions durable across recovery cuts."""

from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from fastapi import HTTPException

from .recovery_fence import (
    CONTROL,
    journal,
    journal_control_present,
    journal_path,
    journal_watermark,
    latest_archive_cut,
    needs_release_record,
    require_dispatch,
)

IDENTITY = ("schedule", "request", "operation", "account", "platform")
REPLACEMENT = ("replacement", "replacementIntent", "dueAt", "onTimeUntil", "expiresAt")
FIELDS = {*IDENTITY, "state", *REPLACEMENT}


def _identity(scope):
    values = tuple(scope[key] for key in IDENTITY)
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise ValueError("Invalid calendar suppression identity")
    return values


def _validate(stop):
    if not isinstance(stop, dict) or stop.keys() != FIELDS:
        raise ValueError("Invalid calendar suppression descriptor")
    _identity(stop)
    replacement = tuple(stop[key] for key in REPLACEMENT)
    if stop["state"] == "withdrawn" and all(value is None for value in replacement):
        return
    if (
        stop["state"] != "superseded"
        or any(not isinstance(value, str) or not value.strip() for value in replacement)
        or stop["replacement"] == stop["schedule"]
    ):
        raise ValueError("Invalid calendar suppression transition")
    due, on_time, expiry = (datetime.fromisoformat(value) for value in replacement[2:])
    if any(value.utcoffset() is None for value in (due, on_time, expiry)) or not due <= on_time <= expiry:
        raise ValueError("Invalid calendar suppression window")


def watermark(db, minimum=0, *, required=False):
    """Verify the append sequence against its durable head and the archive minimum."""
    if type(minimum) is not int or minimum < 0:
        raise ValueError("Invalid calendar suppression watermark")
    schema = dict(db.execute(
        "SELECT name,type FROM sqlite_master WHERE name IN (?,?)",
        ("calendar_suppressions", "calendar_suppression_coverage"),
    ))
    if not schema and minimum == 0 and not required:
        return 0
    if len(schema) != 2 or any(kind != "table" for kind in schema.values()):
        raise ValueError("Calendar suppression journal schema is incomplete")
    markers = db.execute("SELECT singleton,head FROM calendar_suppression_coverage").fetchall()
    lower, upper, count = db.execute(
        "SELECT COALESCE(MIN(seq),1),COALESCE(MAX(seq),0),COUNT(*) FROM calendar_suppressions"
    ).fetchone()
    if (
        len(markers) != 1 or tuple(markers[0]) != (1, upper)
        or lower != 1 or upper != count or upper < minimum
    ):
        raise ValueError("Calendar suppression journal has a missing sequence or coverage marker")
    return upper


def ensure_schema(db):
    """Upgrade a legacy journal inside the caller's transaction."""
    watermark(db)
    db.execute("""CREATE TABLE IF NOT EXISTS calendar_suppressions(
        seq INTEGER PRIMARY KEY CHECK(seq>0), schedule TEXT NOT NULL UNIQUE,
        request TEXT NOT NULL UNIQUE, operation TEXT NOT NULL UNIQUE,
        account TEXT NOT NULL, platform TEXT NOT NULL, descriptor TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS calendar_suppression_coverage(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), head INTEGER NOT NULL CHECK(head>=0))""")
    db.execute("INSERT OR IGNORE INTO calendar_suppression_coverage(singleton,head) VALUES(1,0)")


@contextmanager
def _bound_journal(operations):
    control = Path(operations) / CONTROL
    try:
        path = journal_path(operations)
        if path is None:
            if journal_control_present(control):
                raise ValueError("Independent calendar journal location is missing")
            yield None, 0
            return
        with journal(path) as db:
            latest = latest_archive_cut(path.parent)
            manifest = latest if latest is not None else {}
            journal_watermark(db, manifest.get("externalIntentSeq", 0), cut=latest)
            head = watermark(db, manifest.get("calendarSuppressionSeq", 0),
                             required="calendarSuppressionSeq" in manifest)
            owner = db.execute("SELECT writer,sealed FROM journal_owner WHERE singleton=1").fetchone()
            writer = (control / "writer-id").read_text(encoding="ascii").strip()
            if owner is None or not writer or not owner["writer"] or owner["sealed"] not in (0, 1):
                raise ValueError("Independent calendar journal has no valid owner")
            if owner["writer"] != writer or owner["sealed"]:
                raise HTTPException(423, "独立操作日志写权限已封存或转移，排期操作已暂停")
            if not (control / "hold.json").exists() and needs_release_record(control, latest, writer):
                release = json.loads((control / "release.json").read_text(encoding="utf-8"))
                if release.get("calendarProjection") is not True:
                    raise HTTPException(423, "恢复接管记录尚未核对排期停发，请重新运行恢复对账")
            yield db, head
    except (OSError, ValueError, KeyError, AttributeError, TypeError, sqlite3.Error):
        raise HTTPException(503, "独立排期停发日志不可用，排期操作已暂停") from None


def _decode(row):
    stop = json.loads(row["descriptor"])
    _validate(stop)
    if _identity(stop) != tuple(row[key] for key in IDENTITY):
        raise ValueError("Calendar suppression descriptor and index disagree")
    return stop


def records(db, minimum=0, *, required=False):
    """Load verified suppressions in independent journal order."""
    if not watermark(db, minimum, required=required):
        return []
    return [_decode(row) for row in db.execute("SELECT * FROM calendar_suppressions ORDER BY seq")]


def _lookup(db, identity):
    rows = db.execute(
        """SELECT schedule,request,operation,account,platform,descriptor FROM calendar_suppressions
        WHERE schedule=? OR request=? OR operation=?""",
        identity[:3],
    ).fetchall()
    if not rows:
        return None
    if len(rows) != 1 or tuple(rows[0])[:5] != identity:
        raise HTTPException(409, "独立停发日志与原排期身份冲突")
    return _decode(rows[0])


def lookup(operations, entry_scope):
    """Find a durable suppression for the original calendar identity."""
    with _bound_journal(operations) as (db, head):
        if head:
            return _lookup(db, _identity(entry_scope))
    return None


def register(operations, stop):
    """Record a stop before committing its calendar mutation."""
    require_dispatch(operations)
    with _bound_journal(operations) as (db, head):
        _validate(stop)
        if db is None:
            return stop
        identity = _identity(stop)
        if head:
            existing = _lookup(db, identity)
            if existing is not None:
                if existing == stop:
                    return existing
                raise HTTPException(409, "独立日志已有不同的排期停发决定")
        if db.execute(
            "SELECT 1 FROM intents WHERE kind='scheduled' AND request=?", (stop["request"],)
        ).fetchone():
            raise HTTPException(409, "独立日志已有原请求，须核查原操作")
        ensure_schema(db)
        db.execute(
            """INSERT INTO calendar_suppressions(seq,schedule,request,operation,account,platform,descriptor)
            VALUES(?,?,?,?,?,?,?)""",
            (head + 1, *identity, json.dumps(stop, sort_keys=True, ensure_ascii=False)),
        )
        db.execute("UPDATE calendar_suppression_coverage SET head=? WHERE singleton=1", (head + 1,))
    return stop
