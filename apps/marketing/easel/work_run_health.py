"""Account-scoped, read-only execution diagnostics. No provider or recovery commands."""

from datetime import datetime, timezone
import json
import math
import re
import sqlite3
from types import SimpleNamespace

from fastapi import HTTPException

from . import effect_recovery, flow_schedule, operations_inbox as inbox, work_run_plan as plan
from .operating_accounts_api import selected_scope
from .recovery_fence import require_dispatch
from .work_run_pressure import pressure


def slot_status(db, account, kind):
    slot = plan.capacity(db, account, kind)
    return {"used": slot["used"], "own": 0, "limit": slot["limit"],
            "blocked": bool(slot["wait"])}


def instant(value):
    """Only explicit offsets have a comparable instant. Never assume the server time zone."""
    try:
        dt = datetime.fromisoformat(value)
        return dt.astimezone(timezone.utc).timestamp() if dt.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def deadline_fields(value, now):
    end = instant(value)
    if end is None:
        return {}
    return {"deadline": datetime.fromtimestamp(end, timezone.utc).isoformat(timespec="microseconds"),
            "risk": "overdue" if end <= now else "soon" if end <= now + 3600 else None}


def binding(value):
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError("Invalid generation")
    return value


class BindingScope:
    """Unversioned legacy records remain identifiable. Never expose other bindings' IDs."""
    def __init__(self, generation):
        self.generation = generation
        self.excluded = set()

    def includes(self, kind, key, value):
        if binding(value) in (None, self.generation):
            return True
        self.excluded.add((kind, key))
        return False


def work_snapshot(root, account, scope, now):
    with inbox.ledger(root / "signals.sqlite3", "work_run") as db:
        slots = {key: slot_status(db, account, kind) for key, kind in (("model", "copy"), ("render", "cover"))}
        rows = []
        data = {"slots": slots, "rows": rows, "fees": 0, "billed": 0, "reserved": 0,
                "pending": 0, "unbounded": 0, "simulations": 0}
        if db is None:
            return data
        tables = inbox.tables(db)
        bindings = {}
        if "work_generation_contract" in tables:
            for record in db.execute("""SELECT c.run,json_extract(c.snapshot,'$.bindingGeneration'),
                    json_extract(c.snapshot,'$.accountId') FROM work_generation_contract c
                    JOIN work_run r ON r.id=c.run WHERE r.account=?""", (account,)):
                if record[2] != account:
                    raise ValueError("Mismatched contract")
                bindings[record[0]] = binding(record[1])
        limit = "work_run_fee_limit" in tables
        requests = db.execute(f"""SELECT r.id,r.work,r.revision,q.id AS request,q.state,q.fee_status,q.process_ended,
                  w.deadline,r.state AS run_state,q.fee_cents,a.generation,a.lease_until,a.mode,a.id AS attempt,a.node,n.kind,
                  {'l.ceiling' if limit else 'NULL'} AS ceiling
            FROM work_run_request q JOIN work_run_attempt a ON a.id=q.attempt
            JOIN work_run r ON r.id=a.run JOIN allocation_work w ON w.id=r.work AND w.account=r.account
            JOIN work_run_node n ON n.run=r.id AND n.key=a.node
            {'LEFT JOIN work_run_fee_limit l ON l.request=q.id' if limit else ''}
            WHERE r.account=? ORDER BY q.rowid DESC""", (account,))
        with inbox.ledger(root / "work-run-effects" / "execution.sqlite3", "attempt") as executor:
            for q in requests:
                bound = bindings.get(q["id"])
                if not scope.includes("work", q["id"], bound):
                    continue
                live = q["state"] in {"dispatching", "running", "unknown", "stop_requested"}
                # Global capacity includes every binding. Only count scoped requests as owned.
                released = q["state"] == "unknown" and q["process_ended"] == 1
                if live and q["kind"] == "cover" and not released:
                    slots["render"]["own"] += 1
                elif live and q["kind"] == "copy" and q["mode"] == "dsh":
                    slots["model"]["own"] += 1
                unbilled = False
                if q["mode"] == "simulation":
                    data["simulations"] += 1
                elif q["mode"] == "dsh" and not (
                        q["fee_status"] == "not_submitted" and q["state"] in {"failed", "stopped"}):
                    unbilled = q["fee_cents"] is None or q["fee_status"] in {"unreported", "unknown", "pending"}
                    if unbilled:
                        data["pending"] += 1
                        if q["ceiling"] is None:
                            data["unbounded"] += 1
                        else:
                            data["reserved"] += q["ceiling"]
                    else:
                        data["fees"] += q["fee_cents"]
                        data["billed"] += 1
                if not live and not unbilled:
                    continue
                result = executor.execute("""SELECT json_extract(body,'$.state') FROM attempt
                    WHERE id=? AND request=? AND json_extract(body,'$.accountId')=?
                      AND json_extract(body,'$.attemptId')=id AND json_extract(body,'$.requestId')=request
                      AND json_extract(body,'$.workId')=? AND json_extract(body,'$.runId')=?
                      AND json_extract(body,'$.node')=? AND CAST(json_extract(body,'$.generation') AS TEXT)=?""",
                    (q["attempt"], q["request"], account, q["work"], q["id"], q["node"],
                     str(q["generation"]))).fetchone() if live and executor else None
                if not live:
                    status = "invoice" if q["fee_status"] == "unreported" else "fee"
                elif result and result[0] in {"completed", "failed", "stopped"}:
                    status = "returned"
                elif q["state"] == "stop_requested":
                    status = "stopping"
                elif q["state"] == "unknown" or not result or result[0] != "running" or q["lease_until"] is None:
                    status = "unknown"
                elif q["lease_until"] <= now:
                    status = "expired"
                else:
                    status = "running"
                rows.append({"kind": "render" if q["kind"] == "cover" else "simulation" if q["mode"] == "simulation" else "model",
                             "mode": q["mode"] if q["mode"] in {"dsh", "local", "simulation"} else "unknown",
                             "bindingGeneration": bound, "simulation": q["mode"] == "simulation",
                             **(deadline_fields(q["deadline"], now) if live and q["run_state"] == "active" else {}),
                             "status": status, "id": q["id"], "generation": q["generation"],
                             "requestId": q["request"], "revision": q["revision"], "unbilled": unbilled,
                             "href": plan.resume_href(db, q["work"], q["id"])})
        for r in db.execute("""SELECT r.id,r.revision,r.state,r.work,w.state AS allocation_state,w.deadline
                            FROM work_run r JOIN allocation_work w ON w.id=r.work AND w.account=r.account
                            WHERE r.account=? AND r.state NOT IN ('completed','superseded') ORDER BY r.rowid DESC""",
                            (account,)):
            bound = bindings.get(r["id"])
            if not scope.includes("work", r["id"], bound):
                continue
            nodes = list(db.execute("""SELECT n.key,n.kind,n.state,n.dependencies,t.lease_until,t.mode FROM work_run_node n
                                   LEFT JOIN work_run_attempt t ON t.id=n.attempt AND t.run=n.run AND t.node=n.key
                                   WHERE n.run=?""", (r["id"],)))
            states = {n["state"] for n in nodes}
            adopted = {n["key"] for n in nodes if n["state"] == "adopted"}
            pending = [n for n in nodes if n["state"] == "pending" and set(json.loads(n["dependencies"])) <= adopted]
            claimed = [n for n in nodes if n["state"] == "claimed"]
            if "work_run_queue" in tables:
                tickets = db.execute("""SELECT t.id,t.node,t.resource,t.entered,t.attempt,n.state,a.lease_until
                    FROM work_run_queue t JOIN work_run_node n ON n.run=t.run AND n.key=t.node
                    LEFT JOIN work_run_attempt a ON a.id=t.attempt
                    WHERE t.run=? AND (t.closed IS NULL OR (n.attempt=t.attempt AND n.state='claimed'))""",
                    (r["id"],))
                for ticket in tickets:
                    render = ticket["resource"] == "cover"
                    if ticket["attempt"]:
                        if ticket["lease_until"] > now:
                            slots["render" if render else "model"]["own"] += 1
                        continue
                    if ticket["state"] != "pending" or r["state"] != "active":
                        continue
                    pending = [n for n in pending if n["key"] != ticket["node"]]
                    rows.append({"kind": "work", "mode": "plan", "status": "queued", "simulation": False,
                                 "id": ticket["id"], "revision": r["revision"], "bindingGeneration": bound,
                                 "resources": ["render" if render else "copy"], **deadline_fields(r["deadline"], now),
                                 "waitSeconds": max(0, int(now - ticket["entered"])),
                                 "href": plan.resume_href(db, r["work"], r["id"])})
            timing = deadline_fields(r["deadline"], now)
            resources = []
            mode = "plan"
            if r["state"] == "paused":
                status = "paused"
            elif r["allocation_state"] != "ready" or timing.get("risk") == "overdue":
                status = "allocation"
            elif "work_run_event" in tables and (plan.changes(db, r) or {}).get("blocking"):
                status = "brief"
            elif "complete" in states:
                status = "late"
            elif any(n["lease_until"] is None for n in claimed):
                status = "unknown"
            elif any(n["lease_until"] <= now for n in claimed):
                status = "reclaim"
            elif "failed" in states or "stopped" in states:
                status = "failed" if "failed" in states else "stopped"
                resources = [n for n in nodes if n["state"] == status]
                modes = {n["mode"] for n in resources}
                mode = next(iter(modes)) if len(modes) == 1 and modes <= {"simulation", "local", "dsh"} else "plan"
            elif "needs_image" in states:
                status = "needs_image"
                resources = [n for n in nodes if n["state"] == "needs_image"]
            elif "handoff" in states:
                status = "handoff"
                resources = [n for n in nodes if n["state"] == "handoff"]
            elif claimed:
                status = "claimed"
                resources = claimed
            elif pending and r["state"] == "active":
                status = "ready"
                resources = pending
            else:
                # In-flight attempts are already represented by their exact request above.
                continue
            resource_names = {"copy": "copy", "cover": "render"}
            rows.append({"kind": "work", "mode": mode, "simulation": mode == "simulation", "status": status, "id": r["id"], "revision": r["revision"],
                         "bindingGeneration": bound, **timing,
                         "resources": sorted({resource_names.get(n["kind"], "other") for n in resources}),
                         "href": plan.resume_href(db, r["work"], r["id"])})
        return data


def channels(root, account, scope, now, totals):
    with inbox.ledger(root / "publication-calendar" / "calendar.sqlite3", "entry") as db:
        if db is None:
            return
        for entry in db.execute("SELECT * FROM entry WHERE account=? ORDER BY rowid DESC", (account,)):
            descriptor = json.loads(entry["descriptor"])
            bound = binding(descriptor.get("generation"))
            if not scope.includes("channel", entry["id"], bound):
                continue
            mode = descriptor.get("mode")
            item = effect_recovery.status(db, entry)
            receipt, conflict = effect_recovery.stored_effect(db, entry)
            bill = item["billing"]
            stop = item["remoteStop"] or {}
            state = entry["state"]
            unbilled = bill["status"] == "unreported" or (bill["status"] == "unconfirmed" and bill["quote"] > 0)
            if mode in ("live", "simulation") and bill["status"] == "observed" and type(bill["actual"]) is int:
                totals[mode]["fees"] += bill["actual"]
                totals[mode]["billed"] += 1
            due, expires = instant(entry["due"]), instant(entry["expires"])
            timing = {}
            if state in {"scheduled", "paused", "missed"} and expires is not None:
                timing = deadline_fields(entry["expires"], now)
                if expires == now:  # Channel windows include the final instant.
                    timing["risk"] = "soon"
            if stop.get("cancelRequestId") and stop["channelAcknowledgement"] is None:
                status = "stopping"
            elif conflict or state in {"unknown", "record_pending"} or (state in {"published", "draft", "accepted"} and not receipt):
                status = "unknown"
            elif state == "scheduled":
                if due is None or expires is None or due > expires:
                    status = "window"
                elif now < due:
                    continue
                elif now > expires:
                    status = "missed"
                else:
                    status = "queued"
                    timing["waitSeconds"] = int(now - due)
            elif state in {"dispatching", "paused", "missed", "awaiting_handoff"}:
                status = {"dispatching": "dispatching", "paused": "paused", "missed": "missed", "awaiting_handoff": "handoff"}[state]
            elif unbilled:
                status = "fee"
            else:
                continue
            yield {"kind": "channel", "status": status, "id": entry["id"], "unbilled": unbilled,
                   "mode": mode if mode in ("live", "manual", "simulation") else "unknown",
                   "simulation": mode == "simulation", "bindingGeneration": bound, **timing,
                   "operationId": entry["operation"],
                   "quote": bill["quote"] if unbilled else None,
                   "href": f"#/calendar/schedule/{account}/{entry['id']}/{entry['operation']}"}


def rounds(web, account, scope, now):
    if (web.OPERATING_ACCOUNTS.root / "skills-flow.sqlite3").is_symlink():
        raise ValueError("Unexpected ledger link")
    for item in flow_schedule.inbox(web, account):
        if item["accountId"] != account:
            raise ValueError("Schedule owner mismatch")
        bound = binding(item.get("bindingGeneration"))
        if not scope.includes("schedule", item["id"], bound):
            continue
        status = inbox.RUN_STATUS.get(item["status"], ("unknown",))[0]
        deliveries = item.get("deliveries", [])
        delivered = sum(instant(d.get("deliveredAt")) is not None for d in deliveries)
        if status == "done" and item["gaps"]:
            status = "waiting"
        if status == "done" and item.get("source") == "dsh" and (not deliveries or delivered < len(deliveries)):
            status = "delivery"
        if status in {"done", "stopped"}:
            continue
        mode = {"dsh": "scheduled", "manual": "triggered"}.get(item.get("source"), "unknown")
        row = {"kind": "schedule", "mode": mode,
               "id": item["id"], "bindingGeneration": bound, "status": status,
               "href": inbox.flow_link(item["flowId"], item.get("runId")),
               "drafts": len(item["manuscriptIds"]) if "manuscriptIds" in item else None}
        if item.get("source") == "dsh":
            row.update(delivered=delivered, deliveries=len(deliveries))
        start = instant(item.get("createdAt"))
        if status == "queued" and start is not None and start <= now:
            row["waitSeconds"] = int(now - start)
        yield row


def workflows(web, account, scope, now):
    for item in inbox.workflows(web, account, diagnostics=True):
        if not scope.includes("flow", item["id"], item["generation"]) or item["status"] in {"done", "stopped"}:
            continue
        mode = "trial" if item["trial"] is True else "live" if item["trial"] is False else "unknown"
        row = {"kind": "flow", "status": item["status"], "id": item["id"], "human": item["human"],
               "mode": mode, "simulation": mode == "trial",
               "bindingGeneration": item["generation"], "href": item["target"]}
        start = item["createdAt"]
        if row["status"] == "queued" and type(start) in (int, float) and 0 < start <= now and math.isfinite(start):
            row["waitSeconds"] = int(now - start)
        yield row


def priority(row):
    if row["status"] in {"unknown", "stopping", "returned", "expired", "late"}:
        return 0
    if row.get("risk") == "soon":
        return 1
    if row["status"] in {"queued", "claimed", "ready", "dispatching", "running"}:
        return 2
    if row["status"] in {"invoice", "fee", "missed"} or row.get("risk") == "overdue":
        return 4
    return 3


def diagnostics(directory, request):
    root = directory.root
    selection = selected_scope(root, request)
    if not selection:
        return {"selected": False}
    account, generation = selection
    scope = BindingScope(generation)
    web = SimpleNamespace(OPERATING_ACCOUNTS=directory)
    checked = datetime.now(timezone.utc)
    now = checked.timestamp()
    data = {"selected": True, "accountId": account, "generation": generation, "issues": [], "rows": [],
            "checkedAt": checked.isoformat(), "frozen": False}
    try:
        require_dispatch(root)
    except HTTPException:
        data["frozen"] = True
    for kind in ("work", "channel", "flow", "schedule"):
        try:
            if kind == "work":
                data.update(work_snapshot(root, account, scope, now))
            elif kind == "channel":
                totals = {mode: {"fees": 0, "billed": 0} for mode in ("simulation", "live")}
                data["rows"].extend(list(channels(root, account, scope, now, totals)))
                data["channelFees"] = totals
            elif kind == "schedule":
                data["rows"].extend(list(rounds(web, account, scope, now)))
            else:
                data["rows"].extend(list(workflows(web, account, scope, now)))
        except (sqlite3.Error, IndexError, ValueError, KeyError, TypeError, OSError, HTTPException, AttributeError):
            data["issues"].append(kind)
    data["otherBindings"] = len(scope.excluded)
    # Never pass through stored free text, provider responses, file names or arbitrary links.
    checked_rows = []
    for row in data["rows"]:
        if any(not isinstance(row[k], str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", row[k])
               for k in ("id", "requestId", "operationId") if k in row):
            source = row["kind"] if row["kind"] in {"channel", "flow", "schedule"} else "work"
            if source not in data["issues"]:
                data["issues"].append(source)
            continue
        checked_rows.append(row)
        if not re.fullmatch(r"#/(?:flows|ideas/signal|calendar/schedule)(?:/[a-zA-Z0-9_-]+)*", row["href"] or ""):
            row["href"] = None
        row["priority"] = priority(row)
    data["rows"] = sorted(checked_rows, key=lambda r: (r["priority"], r.get("deadline", "~") if r["priority"] == 1 else "",
                                     -r.get("waitSeconds", -1)))
    data["pressure"] = pressure(data["rows"])
    if selected_scope(root, request) != selection:
        raise HTTPException(409, "账号或授权代次已切换，请重新查看")
    return data
