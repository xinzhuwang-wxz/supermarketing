"""Frozen whole-creative decisions. Each receipt commits with its single-review command."""

from datetime import datetime, timedelta, timezone
import json
import sqlite3
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .creative_approval import asset_permissions, digest, files
from .creative_versions import Review, encoded, timestamp


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workId: UUID
    versionId: UUID


class Prepare(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    accountId: UUID
    commandId: UUID
    actor: str = Field(min_length=1, max_length=160)
    note: str = Field(min_length=1, max_length=2000)
    decision: Literal["approve", "changes"]
    stage: Literal["preview", "delivery"] | None = Field(default=None, exclude_if=lambda value: value is None)
    items: list[Target] = Field(min_length=1, max_length=100)


class Confirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accountId: UUID
    scopeIds: list[UUID] = Field(min_length=1, max_length=100)
    confirmed: Literal[True]


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS creative_review_batch(
        id TEXT PRIMARY KEY, account TEXT NOT NULL, campaign TEXT NOT NULL REFERENCES campaign,
        signature TEXT NOT NULL, body TEXT NOT NULL)""")
    db.execute("""CREATE INDEX IF NOT EXISTS creative_review_batch_owner
                  ON creative_review_batch(account,campaign)""")
    db.execute("""CREATE TABLE IF NOT EXISTS creative_review_scope(
        id TEXT PRIMARY KEY, batch TEXT NOT NULL REFERENCES creative_review_batch,
        body TEXT NOT NULL, result TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS creative_review_scope_batch ON creative_review_scope(batch)")


def read_batch(db, account, campaign, batch):
    row = db.execute("SELECT body FROM creative_review_batch WHERE id=? AND account=? AND campaign=?",
                     (batch, account, campaign)).fetchone()
    if not row:
        raise HTTPException(404, "本账号在此活动中没有这次审稿")
    items = [{**json.loads(item[0]), **json.loads(item[1])} for item in db.execute(
        "SELECT body,result FROM creative_review_scope WHERE batch=? ORDER BY rowid", (batch,)
    )]
    return {**json.loads(row[0]), "items": items}


def snapshot(store, db, account, campaign, work, version):
    store.runs.owner(db, account, work)
    row = store.row(db, version)
    if (row["work"] != work or row["account"] != account or not db.execute(
        "SELECT 1 FROM work_ref WHERE id=? AND campaign=?", (work, campaign)
    ).fetchone()):
        raise HTTPException(403, "作品与选定的账号、活动或工作不一致")
    if store.head(db, work) != version:
        raise HTTPException(409, "已有新版本，请重新选择当前成品")
    body = json.loads(row["body"])
    context = store.valid(account, body)
    owner = store.directory.get(account)
    manifest = files(db, version)
    checks = db.execute("SELECT body FROM creative_generation_review WHERE version=?", (version,)).fetchone()
    reviews, _ = store.approval(db, version)
    return {
        "workId": work, "versionId": version, "number": row["number"], "accountId": account,
        "bindingGeneration": owner["bindingGeneration"], "accountRevision": owner["revision"],
        "permissionDigest": asset_permissions(store, account, body, context),
        "contentDigest": digest([row["body"], manifest]), "fileCount": len(manifest),
        "reviewDigest": digest([reviews, checks[0] if checks else None]),
    }


def prepare(store, account, campaign, req):
    batch = str(req.commandId)
    if len({t.workId for t in req.items}) != len(req.items):
        raise HTTPException(422, "每项工作只能选择一个当前版本")
    with store.db() as db:
        schema(db)
        signature = digest([campaign, req.model_dump(mode="json")])
        old = db.execute("SELECT signature FROM creative_review_batch WHERE id=?", (batch,)).fetchone()
        if old:
            if old[0] != signature:
                raise HTTPException(409, "审稿命令已用于不同范围")
            return read_batch(db, account, campaign, batch)
        items = [snapshot(store, db, account, campaign, str(t.workId), str(t.versionId)) for t in req.items]
        now = datetime.now(timezone.utc)
        body = dict(batchId=batch, accountId=account, campaignId=campaign, decision=req.decision, part="whole",
                    stage=req.stage or "delivery",
                    actor=req.actor, note=req.note, preparedAt=now.isoformat(),
                    expiresAt=(now + timedelta(minutes=30)).isoformat())
        db.execute("INSERT INTO creative_review_batch VALUES(?,?,?,?,?)",
                   (batch, account, campaign, signature, encoded(body)))
        for item in items:
            scope = str(uuid4())
            db.execute("INSERT INTO creative_review_scope VALUES(?,?,?,?)", (
                scope, batch, encoded(dict(item, approvalScopeId=scope)), encoded({"state": "pending"}),
            ))
        return read_batch(db, account, campaign, batch)


def evaluate(store, db, account, campaign, batch, item):
    if timestamp() >= batch["expiresAt"]:
        return {"state": "expired", "message": "确认期限已过，请重新冻结"}
    current = snapshot(store, db, account, campaign, item["workId"], item["versionId"])
    if any(current[key] != item[key] for key in ("bindingGeneration", "permissionDigest")):
        return {"state": "denied", "message": "绑定代次或素材权限已变化，请重新核对"}
    if any(current[key] != item[key] for key in current):
        return {"state": "conflict", "message": "账号、成品或审稿依据已变化，请重新核对"}
    scope = item["approvalScopeId"]
    command = Review(commandId=scope, versionId=item["versionId"], part="whole",
                     decision=batch["decision"], actor=batch["actor"], note=batch["note"], stage=batch.get("stage"))
    store.review_in(db, account, item["workId"], command, scope_id=scope)
    # Recheck external permission stores before committing the new review.
    owner = store.directory.get(account)
    if owner["bindingGeneration"] != item["bindingGeneration"] or owner["revision"] != item["accountRevision"]:
        raise HTTPException(403, "审稿期间账号权限发生变化")
    body = json.loads(store.row(db, item["versionId"])["body"])
    context = store.valid(account, body)
    if asset_permissions(store, account, body, context) != item["permissionDigest"]:
        raise HTTPException(403, "审稿期间素材权限发生变化")
    receipt = store.approval(db, item["versionId"])[0][-1]
    if receipt.get("approvalScopeId") != scope:
        raise HTTPException(409, "审稿记录与原确认范围不一致")
    if receipt["created"] >= batch["expiresAt"]:
        raise HTTPException(410, "确认期限已过，请重新冻结")
    return {"state": "done", "reviewId": receipt["reviewId"], "reviewedAt": receipt["created"]}


def apply_item(store, viewer, account, campaign, batch_id, scope):
    with store.db() as db:
        batch = read_batch(db, account, campaign, batch_id)
        item = next(i for i in batch["items"] if i["approvalScopeId"] == scope)
        if item["state"] not in ("pending", "failed"):
            return
        db.execute("SAVEPOINT single_review")
        try:
            if viewer() != account:
                raise HTTPException(403, "当前账号已切换")
            result = evaluate(store, db, account, campaign, batch, item)
            if viewer() != account:
                raise HTTPException(403, "当前账号已切换")
        except HTTPException as exc:
            db.execute("ROLLBACK TO single_review")
            state = {403: "denied", 404: "conflict", 409: "conflict", 410: "expired"}.get(exc.status_code, "failed")
            result = {"state": state, "message": str(exc.detail)}
        except (sqlite3.OperationalError, OSError):
            db.execute("ROLLBACK TO single_review")
            result = {"state": "failed", "message": "本次读取或写入失败，请核对成品后重试"}
        db.execute("RELEASE single_review")
        result.update(attempts=item.get("attempts", 0) + 1, attemptedAt=timestamp())
        db.execute("UPDATE creative_review_scope SET result=? WHERE id=?", (encoded(result), scope))


def batch_routes(store, viewer):
    router = APIRouter(prefix="/campaigns/{cid}/review-batches")

    @router.get("")
    def history(cid: UUID, request: Request):
        account = viewer(request)
        with store.db() as db:
            schema(db)
            return [read_batch(db, account, str(cid), row[0]) for row in db.execute(
                "SELECT id FROM creative_review_batch WHERE account=? AND campaign=? ORDER BY rowid DESC",
                (account, str(cid)),
            )]

    @router.post("")
    def freeze(cid: UUID, req: Prepare, request: Request):
        account = viewer(request)
        if str(req.accountId) != account:
            raise HTTPException(403, "请先核对当前经营账号")
        return prepare(store, account, str(cid), req)

    @router.post("/{batch}/confirm")
    def confirm(cid: UUID, batch: UUID, req: Confirm, request: Request):
        account = viewer(request)
        if str(req.accountId) != account:
            raise HTTPException(403, "请先核对当前经营账号")
        scopes = list(dict.fromkeys(map(str, req.scopeIds)))
        with store.db() as db:
            schema(db)
            frozen = read_batch(db, account, str(cid), str(batch))
            if not set(scopes).issubset({i["approvalScopeId"] for i in frozen["items"]}):
                raise HTTPException(409, "选择中含有原范围以外的成品")
        for scope in scopes:
            apply_item(store, lambda: viewer(request), account, str(cid), str(batch), scope)
        if viewer(request) != account:
            raise HTTPException(403, "账号已切换，请在原账号查回审稿记录")
        with store.db() as db:
            return read_batch(db, account, str(cid), str(batch))

    return router
