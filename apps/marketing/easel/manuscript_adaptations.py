"""Cross-process receipts for manuscript rewriting and adoption into the draft library."""

from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
import sqlite3
from uuid import uuid4

from fastapi import HTTPException

from .recovery_fence import require_dispatch


def digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@contextmanager
def ledger(accounts):
    try:
        with accounts.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS manuscript_adaptation(
                operation_id TEXT PRIMARY KEY, scope TEXT NOT NULL, payload_hash TEXT NOT NULL,
                model_hash TEXT NOT NULL, prompt_hash TEXT NOT NULL,
                budget INTEGER NOT NULL, attempts INTEGER NOT NULL, native_request TEXT,
                state TEXT NOT NULL, result TEXT, result_hash TEXT,
                started INTEGER NOT NULL DEFAULT (unixepoch()), finished INTEGER)""")
            db.execute("BEGIN IMMEDIATE")
            yield db
    except (OSError, sqlite3.Error, ValueError):
        raise HTTPException(
            503, "改写记录无法核验，请检查本机经营账本，勿重复生成"
        ) from None


def _check_generation(db, scope):
    if scope["accountId"]:
        account = db.execute(
            "SELECT generation,platform FROM account WHERE id=?", (scope["accountId"],)
        ).fetchone()
        if (
            not account
            or account["generation"] != scope["bindingGeneration"]
            or account["platform"] != scope["platform"]
        ):
            raise HTTPException(409, "改写账号或绑定代次已变化，请重新核对")


def _result(row):
    if row["state"] == "rejected":
        raise HTTPException(
            422, "该次改写已结束，模型回复未通过校验，请修改要求或手动编辑"
        )
    if row["state"] != "succeeded":
        raise HTTPException(
            409, "原改写请求已登记，结果待核实，请查回原请求，已暂停重复生成"
        )
    value = json.loads(row["result"])
    if not isinstance(value, dict) or digest(value) != row["result_hash"]:
        raise HTTPException(409, "改写结果记录已变化，请核对本机记录")
    return value


class Adaptation:
    def __init__(self, accounts, operation_id, scope, payload):
        self.accounts = accounts
        self.key = operation_id
        self.scope = scope
        self.encoded = json.dumps(scope, sort_keys=True)
        self.payload_hash = digest(payload)

    def recover(self, *, lookup=False):
        with ledger(self.accounts) as db:
            _check_generation(db, self.scope)
            row = db.execute(
                "SELECT * FROM manuscript_adaptation WHERE operation_id=?", (self.key,)
            ).fetchone()
            if row:
                if (
                    row["scope"] != self.encoded
                    or row["payload_hash"] != self.payload_hash
                ):
                    raise HTTPException(409, "改写编号已用于其他稿件、版本、账号或输入")
                return _result(row)
            if lookup:
                raise HTTPException(404, "尚未登记此改写编号，请核对原请求")
        return None

    def admit(self, model_hash, prompt, budget, *, contract=None):
        require_dispatch(self.accounts.root)
        with ledger(self.accounts) as db:
            _check_generation(db, self.scope)
            if db.execute(
                """SELECT 1 FROM manuscript_adaptation WHERE operation_id=?
                    OR (payload_hash=? AND state='outcome_unknown')""",
                (self.key, self.payload_hash),
            ).fetchone():
                raise HTTPException(409, "该改写已有请求，请先查回原结果，未重复提交")
            db.execute(
                """INSERT INTO manuscript_adaptation
                (operation_id, scope, payload_hash, model_hash, prompt_hash, budget, attempts, state)
                VALUES(?,?,?,?,?,?,0,'outcome_unknown')""",
                (
                    self.key,
                    self.encoded,
                    self.payload_hash,
                    model_hash,
                    digest(prompt),
                    budget,
                ),
            )

            if contract is not None:
                db.execute("""CREATE TABLE IF NOT EXISTS manuscript_generation_input(
                    operation_id TEXT PRIMARY KEY, snapshot TEXT NOT NULL)""")
                db.execute(
                    "INSERT INTO manuscript_generation_input VALUES (?,?)",
                    (self.key, json.dumps(contract, ensure_ascii=False)),
                )

    def attempt(self, prompt):
        require_dispatch(self.accounts.root)
        native = str(uuid4())
        with ledger(self.accounts) as db:
            _check_generation(db, self.scope)
            updated = db.execute(
                """UPDATE manuscript_adaptation SET attempts=attempts+1,
                native_request=?,prompt_hash=? WHERE operation_id=? AND state='outcome_unknown'
                AND attempts<budget AND scope=? AND payload_hash=?""",
                (native, digest(prompt), self.key, self.encoded, self.payload_hash),
            )
            if not updated.rowcount:
                raise HTTPException(409, "改写请求次数已用尽或原始记录已变化")
        return native

    def finish(self, result):
        with ledger(self.accounts) as db:
            _check_generation(db, self.scope)
            updated = db.execute(
                """UPDATE manuscript_adaptation SET state=?, result=?, result_hash=?, finished=unixepoch()
                WHERE operation_id=? AND scope=? AND payload_hash=? AND state='outcome_unknown'""",
                (
                    "succeeded" if result else "rejected",
                    json.dumps(result, ensure_ascii=False),
                    digest(result),
                    self.key,
                    self.encoded,
                    self.payload_hash,
                ),
            )
            if not updated.rowcount:
                raise HTTPException(409, "改写结果未能确认，请核对原请求")


def topic_candidate(operation):
    """Offer an older result for manual comparison only within the same variant and binding."""
    with ledger(operation.accounts) as db:
        row = db.execute(
            "SELECT * FROM manuscript_adaptation WHERE operation_id=?", (operation.key,)
        ).fetchone()
        if not row:
            return None
        scope = json.loads(row["scope"])
        if scope.get("purpose") != "fill-topics" or any(
            operation.scope.get(key) != scope.get(key)
            for key in (
                "manuscriptId",
                "sourceVersion",
                "targetId",
                "platform",
                "accountId",
                "bindingGeneration",
            )
        ):
            raise HTTPException(409, "原话题编号属于其他稿件、账号或绑定代次")
        _check_generation(db, scope)
        if row["state"] == "outcome_unknown":
            raise HTTPException(
                409,
                "原话题生成结果待核实，未重复提交",
                headers={"X-Topic-State": "outcome_unknown"},
            )
        result = _result(row)
        current = (
            row["scope"] == operation.encoded
            and row["payload_hash"] == operation.payload_hash
        )
        return {**result, "revision": scope["targetRevision"], "applicable": current}


def adoption(accounts, key, item, req):
    """Validate a fresh append or recover the exact variant even after a subsequent manual edit."""
    with ledger(accounts) as db:
        row = db.execute(
            "SELECT * FROM manuscript_adaptation WHERE operation_id=?", (key,)
        ).fetchone()
        if not row:
            raise HTTPException(409, "没有对应的改写回执")
        scope = json.loads(row["scope"])
        _check_generation(db, scope)
        result = _result(row)
    if (
        scope.get("purpose")
        or scope.get("manuscriptId") != item["id"]
        or scope["sourceVersion"] != item["sourceVersion"]
        or scope["basisId"]
        or scope["targetId"]
        or req.id
        or req.requestOnly
        or set(req.model_fields_set)
        - {
            "accountId",
            "platform",
            "mode",
            "format",
            "skill",
            "title",
            "body",
            "tags",
            "media",
            "adaptOperationId",
        }
        or any(
            getattr(req, k) != scope[k]
            for k in ("accountId", "platform", "mode", "format", "skill")
        )
        or any(getattr(req, k) != result[k] for k in ("title", "body", "tags", "media"))
    ):
        raise HTTPException(409, "改写回执与当前稿件、账号或成稿不一致")
    receipts = item.setdefault("adaptationReceipts", {})
    if key in receipts:
        existing = next((v for v in item["variants"] if v["id"] == receipts[key]), None)
        if (
            not existing
            or existing["accountId"] != req.accountId
            or existing["platform"] != req.platform
        ):
            raise HTTPException(409, "原平台稿已转移或不可用，请核对稿件记录")
        return existing
    if item.get("latestId", item["id"]) != item["id"]:
        raise HTTPException(409, "已产生新原稿，请核对最新版本")
    return None


def generation_input(accounts, key, item, req):
    """Read a server-owned generation snapshot. Text edits require a fresh check on save."""
    with ledger(accounts) as db:
        row = db.execute(
            "SELECT * FROM manuscript_adaptation WHERE operation_id=?", (key,)
        ).fetchone()
        if not row or row["state"] != "succeeded":
            raise HTTPException(409, "改写预览尚未完成，请先查回原请求")
        scope = json.loads(row["scope"])
        _check_generation(db, scope)
        result = _result(row)
    if item is None:
        if (
            scope.get("purpose")
            or scope.get("manuscriptId")
            or scope.get("platform") != req.metadata.get("platform")
            or scope.get("accountId") != req.metadata.get("accountId", "")
        ):
            raise HTTPException(409, "原稿与创作预览的账号或平台不匹配")
    elif (
        scope.get("purpose")
        or scope.get("manuscriptId") != item["id"]
        or scope.get("sourceVersion") != item["sourceVersion"]
        or scope.get("targetId") != req.id
        or scope.get("targetRevision") != req.revision
        or any(
            scope.get(field) != getattr(req, field)
            for field in ("accountId", "platform", "format", "mode", "skill")
        )
    ):
        raise HTTPException(409, "改写预览的来源、账号或目标版本不匹配，请查回原稿")
    if item and scope.get("basisId"):
        basis = next((v for v in item["variants"] if v["id"] == scope["basisId"]), None)
        if not basis or basis["revision"] != scope["basisRevision"]:
            raise HTTPException(409, "改写参考稿已更新，请核对原文与候选稿")
    contract = result.get("generationContract")
    if not contract:
        raise HTTPException(409, "历史改写没有冻结要求，请保留原结果并人工核对")
    return contract
