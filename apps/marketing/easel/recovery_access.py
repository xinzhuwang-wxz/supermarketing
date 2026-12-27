"""Detach source-instance permissions on private recovery copies, never on the live store."""

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3


def _detach_database(path, *, accounts):
    table = "account_session" if accounts else "objects"
    with closing(sqlite3.connect(path)) as db, db:
        if not db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name=? COLLATE NOCASE", (table,)
        ).fetchone():
            return
        # A recovery operation must never run application-defined side effects.
        if db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='trigger' AND tbl_name=? COLLATE NOCASE", (table,)
        ).fetchone():
            raise ValueError(f"Unexpected recovery trigger on {table}")
        if accounts:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("DELETE FROM account_session")
            return

        # Only the mutable flow head owns a live delegation. Runs and command
        # receipts keep their original grant IDs for attribution and deduplication.
        rows = db.execute("SELECT account,id,body FROM objects WHERE kind='flow'").fetchall()
        for account, key, body in rows:
            flow = json.loads(body)
            if flow.get("grantId"):
                flow["grantId"] = ""
                db.execute(
                    "UPDATE objects SET body=? WHERE account=? AND kind='flow' AND id=?",
                    (json.dumps(flow, ensure_ascii=False), account, key),
                )


def _editorial_access(data):
    # Keep original request hashes and revisions so old enable requests cannot
    # grant access again. Only public subscription definitions are portable.
    safe = {
        key: data[key]
        for key in (
            "owner",
            "revision",
            "requests",
            "feedRevision",
            "feedRequests",
            "feeds",
            "media",
            "archivedSnapshots",
        )
        if key in data
    }
    if data.get("models") or data.get("snapshots") or data.get("arkConfirmed"):
        safe["archivedSnapshots"] = list(
            dict.fromkeys([*safe.get("archivedSnapshots", []), *data.get("snapshots", [])])
        )
        safe["revision"] = safe.get("revision", 0) + 1
    feeds = safe.get("feeds", {})
    if any(row.get("enabled") for row in feeds.values()):
        safe["feedRevision"] = safe.get("feedRevision", 0) + 1
    for key, row in feeds.items():
        fields = ("code", "name", "author", "role", "region", "kind", "version")
        record = {k: row[k] for k in fields if k in row}
        if key.startswith("public-"):
            url = row.get("url", "")
            if url.startswith("https://") and not any(c in url for c in "?#@"):
                record["url"] = url
        feeds[key] = dict(record, enabled=False)
    for key, row in safe.get("media", {}).items():
        source = row.get("source", "")
        if re.search(
            r"(?i)://[^/\s]+@|[?&][^=&]*(?:token|key|auth|secret|session|password|signature)=", source
        ):
            # A signed URL can grant access even when the grant itself is disabled.
            row.pop("source", None)
        fields = (
            "source",
            "license",
            "role",
            "purpose",
            "path",
            "sha256",
            "method",
            "subjectId",
            "revision",
            "operationId",
        )
        safe["media"][key] = dict({k: row[k] for k in fields if k in row}, enabled=False)
    return safe


def _pause_schedule(data):
    config = data["config"]
    if config.get("enabled") or config.get("session") or data.get("pending") or data.get("queued"):
        # A retry of any recorded command would otherwise launch the queued
        # request, even while editing a paused schedule after takeover.
        if data.get("queued"):
            data.setdefault("recoveryQueue", []).append(data.pop("queued"))
        if data.get("pending"):
            data["recoveryPending"] = data.pop("pending")
        data.update(pending="", revision=data["revision"] + 1)
        data["error"] = "恢复后定时已暂停，请核对原轮次并重新保存设置。"
        config.update(enabled=False, rules=[])
        config.pop("session", None)


def detach_access(relative: Path, path: Path) -> bool:
    """Detach live access and report whether the database needs a second integrity check."""
    parts = tuple(p.casefold().rstrip(" .") for p in relative.parts)
    if parts in {("operations", "accounts.sqlite3"), ("operations", "skills-flow.sqlite3")}:
        _detach_database(path, accounts=parts[1] == "accounts.sqlite3")
        return True
    schedule = (
        len(parts) == 3 and parts[:2] == ("operations", "flow-schedules") and parts[2].endswith(".json")
    )
    editorial = (
        len(parts) == 4
        and parts[:2] == ("operations", "editorial-flow")
        and parts[3] in {"access.json", "schedule-budget.json"}
    )
    if not (schedule or editorial):
        return False
    try:
        data = json.loads(path.read_bytes())
        if schedule:
            _pause_schedule(data)
        elif parts[3] == "access.json":
            data = _editorial_access(data)
        else:
            data["active"] = ""
        path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    except (ValueError, TypeError, AttributeError, KeyError) as error:
        raise ValueError(f"Invalid access record in {relative}") from error
    return False
