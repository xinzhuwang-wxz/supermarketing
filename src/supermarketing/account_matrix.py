"""Read the operating matrix directly from committed account and work ledgers."""

from contextlib import closing
import json
import sqlite3
from fastapi import APIRouter, Query


def snapshot(directory, offset=0, limit=25):
    result = {
        "total": 0,
        "offset": offset,
        "accounts": [],
        "signals": 0,
        "allocations": 0,
        "adopted": 0,
        "backlog": {
            "unmatched": 0,
            "unallocated": 0,
            "readyWork": 0,
            "localNodes": 0,
            "pendingAdoption": 0,
            "materialWait": 0,
            "humanWait": 0,
            "externalWait": 0,
            "localFailures": 0,
            "modelWait": 0,
        },
        "watermark": {"signal": 0, "allocation": 0, "runEvent": 0},
    }
    catalog = directory.root / "accounts.sqlite3"
    if not catalog.is_file():
        return result
    with closing(
        sqlite3.connect(catalog.as_uri() + "?mode=ro", uri=True, timeout=10)
    ) as db:
        db.row_factory = sqlite3.Row
        source = directory.root / "signals.sqlite3"
        has_ledger = source.is_file()
        if has_ledger:
            db.execute("ATTACH DATABASE ? AS ledger", (source.as_uri() + "?mode=ro",))
        db.execute("BEGIN")
        # A concurrent initializer can create the file before committing its schema.
        if db.execute("SELECT 1 FROM main.sqlite_master LIMIT 1").fetchone() is None:
            return result
        tables = (
            {
                r[0]
                for r in db.execute(
                    "SELECT name FROM ledger.sqlite_master WHERE type='table'"
                )
            }
            if has_ledger
            else set()
        )
        result["total"] = db.execute("SELECT count(*) FROM main.account").fetchone()[0]
        accounts = [
            dict(r)
            for r in db.execute(
                "SELECT id,platform,name FROM main.account ORDER BY rowid LIMIT ? OFFSET ?",
                (limit, offset),
            )
        ]
        result["accounts"] = accounts
        backlog = result["backlog"]
        if "opportunity" not in tables:
            return result
        result["signals"], result["watermark"]["signal"] = db.execute(
            "SELECT count(*),COALESCE(max(rowid),0) FROM ledger.signal"
        ).fetchone()
        if "match_run" not in tables:
            backlog["unmatched"] = db.execute(
                "SELECT count(*) FROM ledger.opportunity WHERE state!='closed'"
            ).fetchone()[0]
            return result
        backlog["unmatched"] = db.execute(
            """SELECT count(*) FROM ledger.opportunity o WHERE o.state!='closed'
            AND NOT EXISTS (SELECT 1 FROM ledger.match_run m WHERE m.opportunity=o.id)"""
        ).fetchone()[0]
        if "allocation" not in tables:
            backlog["unallocated"] = db.execute(
                "SELECT count(*) FROM ledger.match_run"
            ).fetchone()[0]
            return result
        result["allocations"], result["watermark"]["allocation"] = db.execute(
            "SELECT count(*),coalesce(max(rowid),0) FROM ledger.allocation"
        ).fetchone()
        backlog["unallocated"] = db.execute(
            """SELECT count(*) FROM ledger.match_run m
            WHERE m.rowid=(SELECT max(latest.rowid) FROM ledger.match_run latest WHERE latest.opportunity=m.opportunity)
            AND NOT EXISTS (SELECT 1 FROM ledger.allocation a WHERE a.run=m.id)"""
        ).fetchone()[0]
        by_state = dict(
            db.execute(
                "SELECT state,count(*) FROM ledger.allocation_work GROUP BY state"
            )
        )
        result["adopted"] = by_state.get("adopted", 0)
        backlog["materialWait"] = by_state.get("waiting", 0)
        backlog["readyWork"] = by_state.get("ready", 0)
        if "work_run" in tables:
            backlog["readyWork"] = db.execute(
                """SELECT count(*) FROM ledger.allocation_work w WHERE w.state='ready'
                AND NOT EXISTS (SELECT 1 FROM ledger.work_run r WHERE r.work=w.id)"""
            ).fetchone()[0]
            backlog["pendingAdoption"] = db.execute(
                """SELECT count(*) FROM ledger.allocation_work w WHERE w.state='ready'
                AND EXISTS (SELECT 1 FROM ledger.work_run r WHERE r.work=w.id AND r.state='completed')"""
            ).fetchone()[0]
            counts = dict(
                db.execute(
                    """SELECT CASE WHEN n.state='handoff' THEN 'humanWait'
                WHEN n.state IN ('failed','stopped') THEN 'localFailures'
                WHEN n.state IN ('unknown','stop_requested') THEN 'externalWait'
                WHEN n.state='running' AND t.mode='dsh' THEN 'modelWait' ELSE 'localNodes' END category,count(*)
                FROM ledger.work_run_node n JOIN ledger.work_run r ON r.id=n.run
                LEFT JOIN ledger.work_run_attempt t ON t.id=n.attempt
                WHERE r.state!='completed' AND n.state!='adopted'
                AND (n.state!='pending' OR NOT EXISTS (SELECT 1 FROM json_each(n.dependencies) dep
                    JOIN ledger.work_run_node parent ON parent.run=n.run AND parent.key=dep.value AND parent.state!='adopted'))
                GROUP BY category"""
                )
            )
            backlog.update(counts)
            result["watermark"]["runEvent"] = db.execute(
                "SELECT coalesce(max(id),0) FROM ledger.work_run_event"
            ).fetchone()[0]
        for a in accounts:
            latest = db.execute(
                """SELECT d.detail,l.created FROM ledger.allocation_decision d
                JOIN ledger.allocation l ON l.id=d.allocation WHERE d.account=? ORDER BY d.rowid DESC LIMIT 1""",
                (a["id"],),
            ).fetchone()
            if latest:
                decision = json.loads(latest["detail"])
                a["decision"] = {
                    k: decision.get(k)
                    for k in (
                        "state",
                        "reason",
                        "work",
                        "next_review",
                        "unselected_windows",
                        "cold_start",
                    )
                }
                a["updated"] = latest["created"]
            if "work_run" in tables:
                delivery = db.execute(
                    """SELECT r.id AS run,r.work FROM ledger.work_run r
                    JOIN ledger.allocation_work w ON w.id=r.work
                    WHERE w.state='adopted' AND w.account=? AND r.state='completed'
                    ORDER BY r.rowid DESC LIMIT 1""",
                    (a["id"],),
                ).fetchone()
                if delivery:
                    a["delivery"] = dict(delivery)
        return result


def routes(directory):
    router = APIRouter(prefix="/api/account-matrix")

    @router.get("")
    def page(
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=25, ge=1, le=100),
    ):
        return snapshot(directory, offset, limit)

    return router
