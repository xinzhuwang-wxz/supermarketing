"""Read-only comparison of public declarations. Never project merged account rules."""

from __future__ import annotations

import json
import re
import sqlite3

from . import editorial_flow_requirements as rules
from .dispatch_authority import readonly
from .generation_contract import _skill_rules, validate_rules
from .skills_flow.graph import SECRET_VALUE, digest, ident, require
from .skills_flow.service import load, version_of

_FIELDS = ("kind", "mode", "min", "max", "role", "metric", "evidence", "value", "rework")
_INVALID = (KeyError, IndexError, AttributeError, TypeError, ValueError, OSError, RecursionError)


def projection(skills):
    """Read only fenced declarations in the selected skills' public entry points."""
    rows = []
    for skill in skills:
        entries = _skill_rules("SKILL.md", skill["files"]["SKILL.md"], "", False)
        for entry in entries:
            if entry.get("platform", "wechat-oa") != "wechat-oa":
                continue
            row = {k: entry[k] for k in _FIELDS if k in entry}
            if any(SECRET_VALUE.search(v) for v in row.values() if isinstance(v, str)):
                raise ValueError("交稿声明含敏感信息")
            rows.append({"skill": skill["name"], "mode": "hard", **row})
    return rows


def _saved(rows, release):
    if not isinstance(rows, list):
        raise ValueError
    for row in rows:
        if row["skill"] not in release["skills"] or row.keys() - {"skill", *_FIELDS}:
            raise ValueError
        validate_rules([{k: v for k, v in row.items() if k != "skill"}])
        if any(SECRET_VALUE.search(v) for v in row.values() if isinstance(v, str)):
            raise ValueError
    return rows


def _collectors(snapshot, prefix=()):
    require(
        len(prefix) < 5
        and digest({k: v for k, v in snapshot.items() if k != "digest"}) == snapshot["digest"],
        "原流程快照损坏",
        409,
    )
    for node, pin in snapshot["nodes"].items():
        path = (*prefix, node)
        if pin["kind"] == "subflow":
            yield from _collectors(pin["subflow"], path)
        elif pin["kind"] == "editorial.collect":
            yield path, snapshot, pin


def _runs(db, account, generation, snapshot):
    # Filter in the ledger before decoding any run. Skip damaged unrelated records.
    query = """
        SELECT id, body FROM objects WHERE account=? AND kind='run'
        AND CASE WHEN json_valid(body) THEN
            json_extract(body,'$.flowId')=? AND json_extract(body,'$.version')=?
            AND json_extract(body,'$.bindingGeneration')=? AND json_extract(body,'$.trial')=0
            AND json_extract(body,'$.snapshot.digest')=?
        END ORDER BY updated DESC
    """
    for key, body in db.execute(
        query, (account, snapshot["flowId"], snapshot["version"], generation, snapshot["digest"])
    ):
        try:
            run = json.loads(body)
            if (
                ident(key)
                and run["id"] == key
                and run["accountId"] == account
                and run["trial"] is False
                and run["snapshot"] == snapshot
            ):
                yield run
        except _INVALID:
            continue


def _historical(service, db, account, generation, root, path, snapshot, pin):
    original = pin["config"]
    release = original.get("generationProfile")
    if not release or pin["frozen"].get("generationProfile") != release:
        return None
    for run in _runs(db, account, generation, root):
        try:
            ctx = dict(
                app=service.app,
                accountId=account,
                bindingGeneration=generation,
                flowId=snapshot["flowId"],
                version=snapshot["version"],
                runId=run["id"],
                trial=False,
            )
            for step in run["steps"]:
                if (
                    step["status"] != "completed"
                    or step["flowId"] != ctx["flowId"]
                    or step["version"] != ctx["version"]
                    or step["nodeId"] != path[-1]
                ):
                    continue
                # Iteration segments are not part of the editor's static subflow path.
                if tuple(re.sub(r"[^/]+\[\d+\]/", "", step["path"]).split("/")) != path:
                    continue
                packet = step["output"]["editorial"]
                config = packet["config"]
                if (
                    packet["stage"] != "collect"
                    or config["generationProfile"] != release
                    or any(config.get(k) != original.get(k) for k in ("method", "profileId", "snapshot"))
                ):
                    continue
                contract = rules.frozen(ctx, config)
                workflow = contract["workflow"]
                if (
                    workflow.get("flowDigest", snapshot["digest"]) != snapshot["digest"]
                    or workflow.get("nodeId", path[-1]) != path[-1]
                ):
                    continue
                return projection(s for s in contract["skills"] if s["name"] in release["skills"])
        except _INVALID:
            continue
    return None


def _item(service, db, account, generation, root, path, snapshot, pin):
    config = pin["config"]
    profile = config.get("profileId") or config["method"]
    previous, origin = None, "unavailable"
    try:
        if "editorialRequirements" in pin:
            previous = _saved(pin["editorialRequirements"], config["generationProfile"])
            origin = "snapshot"
        else:
            previous = _historical(service, db, account, generation, root, path, snapshot, pin)
            if previous is not None:
                origin = "run"
    except _INVALID:
        pass
    try:
        release, skills = rules._selection(config)
        current = projection(skills)
    except _INVALID:
        current = release = None
    return dict(
        path=" / ".join(path),
        profileId=profile,
        origin=origin,
        previous=previous,
        current=current,
        currentRelease=release,
    )


def changes(service, account, query):
    flow_id, version = query
    require(account, "请先选择经营账号", 403)
    generation = service.account(account)
    with readonly(service.root / "skills-flow.sqlite3") as db:
        require(db is not None, "找不到本机工作流", 404)
        try:
            flow = load(db, account, "flow", flow_id)
            root = version_of(flow, version)
            require(
                flow["id"] == root["flowId"] == flow_id and root["version"] == version,
                "请核对流程及版本",
                409,
            )
            items = [
                _item(service, db, account, generation, root, path, snapshot, pin)
                for path, snapshot, pin in _collectors(root)
            ]
        except (*_INVALID, sqlite3.DatabaseError):
            require(False, "请核对本机工作流快照", 409)
    require(service.account(account) == generation, "账号绑定已变化，请刷新", 403)
    return dict(accountId=account, bindingGeneration=generation, flowId=flow_id, version=version, items=items)
