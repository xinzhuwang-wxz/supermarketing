"""Versioned marketing dependencies and the account-scoped execution inspector."""
from hashlib import sha256
import json
from pathlib import Path
import re
import time

from fastapi import HTTPException

from . import work_generation

GUARD = Path(__file__).resolve().parents[1] / "dsh/work-copy-guard.mjs"


def guard_version():
    try:
        return sha256(GUARD.read_bytes()).hexdigest()
    except OSError:
        return None


def pin(contract):
    guard = guard_version()
    if not guard:
        raise HTTPException(409, "缺少正文安全插件 marketing-work-copy-guard")
    return {"preset": "marketing-work-copy", "guard": guard,
            "version": sha256(f"marketing-work-copy:{guard}:{contract}".encode()).hexdigest()}


def mismatch(original):
    if not original:
        return ""
    current = guard_version()
    if current == original["guard"]:
        return ""
    return ("正文插件 marketing-work-copy-guard 不兼容，原版 " + original["guard"][:12]
            + "，当前" + (current[:12] if current else "未安装") + "。请恢复原版或开始后续运行。")


def require_guard(db, rid):
    row = db.execute("SELECT detail FROM work_run_event WHERE run=? AND kind='admitted'", (rid,)).fetchone()
    issue = mismatch(json.loads(row[0]).get("composition")) if row else ""
    if issue:
        raise HTTPException(409, issue)


def options(conf, generation):
    """Only explicitly authorized text-only methods. No implicit routing on failure."""
    rows = conf.get("alternatives")
    if not isinstance(rows, list) or len(rows) > 32:
        return []
    choices = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        model = item.get("model")
        cents = item.get("maxRequestFeeCents")
        endpoint = item.get("endpointId")
        expiry = item.get("expires")
        if (not isinstance(model, str) or model == conf["model"]
                or not re.fullmatch(r"supermarketing-[a-z0-9_-]{1,64}/[^\s]{1,180}", model)
                or item.get("capability") != "marketing-work-copy"
                or type(item.get("bindingGeneration")) is not int or item["bindingGeneration"] != generation
                or type(cents) is not int or not 0 < cents <= 10**12
                or type(expiry) not in (int, float) or not time.time() < expiry <= 10**12
                or item.get("protocol") not in ("openai", "responses", "anthropic")
                or not isinstance(endpoint, str) or not re.fullmatch("[a-f0-9]{12}", endpoint)):
            continue
        entry = dict(model=model, ceiling=cents, endpointId=endpoint, protocol=item["protocol"],
                     bindingGeneration=generation, primary=conf["model"])
        entry["choice"] = sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()
        choices.append(entry)
    return [row for row in choices if sum(r["model"] == row["model"] for r in choices) == 1]


def inspect(store, account, *, run_id=None, skill=None):
    if not run_id:
        from .read_ledger import ledger
        with ledger(store.directory.root / "signals.sqlite3", "work_run") as existing:
            if existing is None:
                return {"runs": []}
    with store.db() as db:
        if run_id:
            record = db.execute("SELECT * FROM work_run WHERE account=? AND id=?", (account, run_id)).fetchone()
            if not record:
                raise HTTPException(404, "当前账号下未找到该运行")
            contract = work_generation.snapshot(db, record)
            work_generation.require_binding(store.directory, contract)
            if not contract:
                raise HTTPException(409, "历史运行没有组合快照")
            view = store.view(db, record)
            original = next((e["detail"].get("composition") for e in view["events"] if e["kind"] == "admitted"), None)
            return {
                "run": run_id, "work": record["work"], "method": record["method"], "package": record["package"],
                "generation": contract["bindingGeneration"], "manifest": view["manifestId"], "original": original,
                "issue": mismatch(original), "primary": contract["primarySkill"],
                "skills": [{"name": s["name"], "digest": s["digest"]} for s in contract["skills"]],
                "resume": view["queue"].get("resumeHref"),
                "nodes": [{"label": n["label"], "artifact": n["artifact"], "key": n["key"]} for n in view["nodes"]],
                "requests": [{k: row.get(k) for k in (
                    "requestId", "node", "generation", "sessionId", "turnId", "model", "admission",
                    "usage", "route", "stageManifestId", "feeStatus", "feeCents", "mode", "state",
                )} for row in view["requests"]],
            }
        generation = store.directory.get(account)["bindingGeneration"]
        return {"runs": [dict(r) for r in db.execute("""
            SELECT r.id, r.method, r.branch, r.created FROM work_run r
            JOIN work_generation_contract c ON c.run=r.id WHERE r.account=?
            AND json_extract(c.snapshot,'$.primarySkill')=?
            AND json_extract(c.snapshot,'$.bindingGeneration') IS ?
            ORDER BY r.rowid DESC LIMIT 30""", (account, skill, generation))]}
