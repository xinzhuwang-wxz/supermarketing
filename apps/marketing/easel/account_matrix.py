"""Read the operating matrix directly from committed account and work ledgers."""

from contextlib import closing
import json
import sqlite3
from fastapi import APIRouter, HTTPException, Query, Request, Response
from .candidate_routing import visible_decision
from .manual_publish import PLATFORMS
from .account_package_profile import public_profile
from .account_directory_page import identity_labels, search_clause
from .operating_accounts_api import selected_scope


def snapshot(directory, offset=0, limit=25, *, viewer=None, platform="", brand="", group="", binding="",
             query="", decision=""):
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
    source = directory.root / "signals.sqlite3"
    has_ledger = source.is_file()
    if not catalog.is_file() and not has_ledger:
        return result
    # Campaigns and signals can precede account setup. Avoid creating a catalog on read.
    database = catalog.resolve().as_uri() + "?mode=ro" if catalog.is_file() else ":memory:"
    with closing(sqlite3.connect(database, uri=True, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        if has_ledger:
            db.execute("ATTACH DATABASE ? AS ledger", (source.resolve().as_uri() + "?mode=ro",))
        db.execute("BEGIN")
        # A concurrent initializer can create the file before committing its schema.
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
        # Preserve the allocation decision, but show its work's later adoption in both the
        # filter and card. Older ledgers without work links retain their recorded state.
        state = "json_extract(d.detail,'$.state')"
        if "allocation_work" in tables and "work" in {
            row[1] for row in db.execute("PRAGMA ledger.table_info(allocation_decision)")
        }:
            state = f"""CASE WHEN {state}='ready' AND EXISTS (
                SELECT 1 FROM ledger.allocation_work w
                WHERE w.id=d.work AND w.account=d.account AND w.state='adopted'
            ) THEN 'adopted' ELSE {state} END"""
        accounts = result["accounts"]
        if db.execute("SELECT 1 FROM main.sqlite_master LIMIT 1").fetchone():
            columns = {row[1] for row in db.execute("PRAGMA main.table_info(account)")}
            versions = ",a.generation,a.revision" if {"generation", "revision"} <= columns else ""
            if viewer:
                current = db.execute(f"SELECT id,platform,name{versions} FROM main.account a WHERE id=?", (viewer,)).fetchone()
                if current:
                    result["active"] = dict(current)
            packages = db.execute("SELECT 1 FROM main.sqlite_master WHERE name='package_head'").fetchone()
            has_grants = "grant_id" in columns
            bound = "a.grant_id IS NOT NULL" if has_grants else "NULL"
            metadata = "v.body AS body,h.active AS version" if packages else "NULL AS body,NULL AS version"
            join = """LEFT JOIN main.package_head h ON h.account=a.id AND h.active>0
                LEFT JOIN main.package_version v ON v.account=h.account AND v.version=h.active""" if packages else ""
            source_rows = f"""WITH directory AS (
                SELECT a.rowid AS seq,a.id,a.platform,a.name{versions},{bound} AS bound,{metadata},
                    count(*) OVER (PARTITION BY a.platform,a.name) AS peers
                FROM main.account a {join}
            ) """
            where = """ WHERE (?='' OR platform=?) AND (?='' OR trim(json_extract(body,'$.brand'))=?)
                AND (?='' OR trim(json_extract(body,'$.group'))=?)
                AND (?='' OR bound=?)"""
            values = (platform, platform, brand, brand, group, group, binding, int(binding == "bound"))
            where += search_clause(db, query, {key: value[0] for key, value in PLATFORMS.items()}, viewer)
            if decision:
                if {"allocation_decision", "allocation"} <= tables:
                    where += f""" AND coalesce((
                        SELECT {state} FROM ledger.allocation_decision d
                        JOIN ledger.allocation l ON l.id=d.allocation WHERE d.account=directory.id
                        ORDER BY d.rowid DESC LIMIT 1
                    ),'none')=?"""
                    values += (decision,)
                elif decision != "none":
                    where += " AND 0"
            result["total"] = db.execute(source_rows + "SELECT count(*) FROM directory" + where, values).fetchone()[0]
            if has_grants:
                options = {"platform": set(), "brand": set(), "group": set()}
                for row in db.execute(source_rows + """SELECT DISTINCT platform,trim(json_extract(body,'$.brand')),
                        trim(json_extract(body,'$.group')) FROM directory"""):
                    for key, value in zip(options, row):
                        if value:
                            options[key].add(value)
                result["options"] = {key: sorted(items) for key, items in options.items()}
            for row in db.execute(source_rows + "SELECT * FROM directory" + where + " ORDER BY seq LIMIT ? OFFSET ?",
                                  (*values, limit, offset)):
                entry = dict(row)
                entry.pop("seq")
                if not has_grants:
                    entry.pop("bound")
                else:
                    entry["bound"] = bool(entry["bound"])
                version, body = entry.pop("version"), entry.pop("body")
                if body:
                    entry["overview"] = public_profile(json.loads(body), version, entry["id"] == viewer)
                if entry.pop("peers") > 1:
                    entry.update(identity_labels(db, entry["id"]))
                accounts.append(entry)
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
        pending = """SELECT count(*) FROM ledger.match_run m
            JOIN ledger.opportunity o ON o.id=m.opportunity
            WHERE o.state!='closed' AND m.rowid=(
                SELECT max(latest.rowid) FROM ledger.match_run latest WHERE latest.opportunity=m.opportunity
            )"""
        if "allocation" in tables:
            pending += " AND NOT EXISTS (SELECT 1 FROM ledger.allocation a WHERE a.run=m.id)"
        backlog["unallocated"] = db.execute(pending).fetchone()[0]
        if "allocation" not in tables:
            return result
        result["allocations"], result["watermark"]["allocation"] = db.execute(
            "SELECT count(*),coalesce(max(rowid),0) FROM ledger.allocation"
        ).fetchone()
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
                WHERE r.state NOT IN ('completed','superseded','paused') AND n.state!='adopted'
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
                f"""SELECT d.detail,l.created,{state} AS current_state FROM ledger.allocation_decision d
                JOIN ledger.allocation l ON l.id=d.allocation WHERE d.account=? ORDER BY d.rowid DESC LIMIT 1""",
                (a["id"],),
            ).fetchone()
            if latest:
                decision = visible_decision(json.loads(latest["detail"]), viewer)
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
                if latest["current_state"] == "adopted" and a["decision"]["state"] == "ready":
                    a["decision"].update(state="adopted", next_review=None)
                a["updated"] = latest["created"]
            if "work_run" in tables:
                delivery = db.execute(
                    """SELECT r.id AS run,r.work FROM ledger.work_run r
                    JOIN ledger.allocation_work w ON w.id=r.work AND w.account=r.account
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
        request: Request, response: Response,
        platform: str = "", brand: str = "", group: str = "",
        binding: str = Query(default="", pattern="^(bound|unbound|)$"),
        query: str = Query(default="", max_length=240),
        decision: str = Query(default="", pattern="^(ready|waiting|deferred|adopted|expired|needs_reevaluation|none|)$"),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=25, ge=1, le=100),
    ):
        selection = selected_scope(directory.root, request)
        result = snapshot(directory, offset, limit, viewer=selection[0] if selection else None, platform=platform,
                          brand=brand, group=group, binding=binding, query=query, decision=decision)
        if selected_scope(directory.root, request) != selection:
            raise HTTPException(409, "账号或绑定版本已更改，请刷新矩阵")
        response.headers["Cache-Control"] = "private, no-store"
        return result

    return router
