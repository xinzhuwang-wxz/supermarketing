"""Immutable annotations and account decisions over the SKU library's asset versions."""

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import sqlite3
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field


def create_tables(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS asset_origin(
          child TEXT PRIMARY KEY REFERENCES asset, parent_version INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS asset_command(
          id TEXT PRIMARY KEY, signature TEXT NOT NULL, receipt TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS asset_assessment(
          asset TEXT REFERENCES asset, account TEXT, generation INTEGER, usage TEXT,
          purpose TEXT, fragment INTEGER, revision INTEGER, body TEXT NOT NULL,
          PRIMARY KEY(asset,account,generation,usage,purpose,fragment,revision));
        CREATE INDEX IF NOT EXISTS derived_asset ON asset(parent);
    """)


class Baseline(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    commandId: UUID
    accountId: UUID | None
    bindingGeneration: int | None = Field(ge=0)
    assetVersion: int = Field(ge=1)
    accessVersion: str = Field(min_length=64, max_length=64)


class Adoption(Baseline):
    fragment: int | None = Field(default=None, ge=1)


class Assessment(Baseline):
    accountId: UUID
    bindingGeneration: int = Field(ge=0)
    expected: int = Field(ge=0)
    usage: Literal["research", "production"]
    purpose: str = Field(min_length=1, max_length=120)
    decision: Literal["采纳", "限制", "拒绝"]
    reason: str = Field(min_length=1, max_length=2000)
    evidence: str = Field(min_length=1, max_length=2000)
    scope: str = Field(min_length=1, max_length=500)
    fragment: int | None = Field(default=None, ge=1)
    dimension: Literal[
        "技术可用性",
        "事实与使用条件",
        "用途相关性",
        "账号契合",
        "返工与成本",
        "平台表现",
    ]
    window: str = Field(default="", max_length=120)


@contextmanager
def scope(directory, request, baseline=None):
    from . import sku_library as sku

    from .operating_accounts_api import sessions, token_digest

    with directory.db() as accounts:
        sessions(accounts)
        accounts.execute("BEGIN IMMEDIATE" if baseline else "BEGIN")
        selected = accounts.execute(
            """SELECT a.id,a.generation FROM account_session s
            JOIN account a ON a.id=s.account_id WHERE s.handle=?""",
            (token_digest(request),),
        ).fetchone()
        viewer = tuple(selected) if selected else (None, None)
        if baseline and viewer != (
            str(baseline.accountId) if baseline.accountId else None,
            baseline.bindingGeneration,
        ):
            raise HTTPException(
                409, "经营账号或绑定代次已变化，请重新选择账号并核对素材"
            )
        with sku.connect(directory.root) as db:
            yield db, *viewer


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def access_version(db, asset):
    from . import sku_library as sku

    chain = []
    while asset:
        acl = db.execute(
            "SELECT version FROM asset_acl_revision WHERE asset=?", (asset["id"],)
        ).fetchone()
        chain.append(
            (
                asset["id"],
                asset["version"],
                acl[0] if acl else 1,
                sku.latest(db, asset["sku"], asset["variant"]),
            )
        )
        asset = sku.current(db, asset["parent"]) if asset["parent"] else None
    return digest(chain)


def commit(db, asset, baseline, body, save):
    key = str(baseline.commandId)
    payload = body.model_dump()
    # Keep signatures of commands submitted before annotation certainty was available.
    if payload.get("certainty") is None:
        payload.pop("certainty", None)
    signature = digest([asset["id"], baseline.model_dump(), payload])
    previous = db.execute("SELECT * FROM asset_command WHERE id=?", (key,)).fetchone()
    if previous:
        if previous["signature"] != signature:
            raise HTTPException(409, "此操作编号已用于其他内容，请核对原操作")
        return json.loads(previous["receipt"])
    if (
        asset["version"] != baseline.assetVersion
        or access_version(db, asset) != baseline.accessVersion
    ):
        raise HTTPException(409, "素材、来源、事实或授权已变更，请重新核对")
    result = {"commandId": key, **save()}
    db.execute(
        "INSERT INTO asset_command VALUES(?,?,?)", (key, signature, json.dumps(result))
    )
    return result


def uses(db, asset, account, generation, active, readable):
    """Keep unscoped legacy receipts and only this viewer's new selections."""
    from . import sku_library as sku

    result = []
    asset_id = asset["id"]
    access = access_version(db, asset)
    if readable and db.execute("SELECT 1 FROM use_log WHERE asset=? LIMIT 1", (asset_id,)).fetchone():
        try:
            sku.verify_source_bytes(db, sku.allow(db, asset_id, "production", account))
        except HTTPException:
            readable = False
    for row in db.execute(
        """SELECT u.*,c.receipt FROM use_log u LEFT JOIN asset_command c ON c.id=u.id
           WHERE u.asset=? ORDER BY u.rowid DESC""",
        (asset_id,),
    ):
        item = dict(row)
        receipt = item.pop("receipt")
        if receipt:
            choice = json.loads(receipt)
            if (choice["accountId"], choice["bindingGeneration"]) != (account, generation):
                continue
            fragment = choice["fragment"]
            item["current"] = (
                readable
                and choice["assetVersion"] == asset["version"]
                and choice.get("accessVersion") == access
                and (fragment is None or fragment in active)
            )
            if fragment is not None:
                item["fragment"] = fragment
        result.append(item)
    return result


def evaluate(db, asset_id, account, change):
    from . import sku_library as sku

    asset = sku.allow(db, asset_id, change.usage, account)

    def save():
        sku.verify_source_bytes(db, asset)
        if change.fragment and not any(
            f["version"] == change.fragment
            for f in sku.fragments(db, asset_id, change.usage, account)
        ):
            raise HTTPException(409, "所选标注已失效，请重新定位")
        key = (
            asset_id,
            account,
            change.bindingGeneration,
            change.usage,
            change.purpose,
            change.fragment or 0,
        )
        head = db.execute(
            """SELECT COALESCE(MAX(revision),0) FROM asset_assessment WHERE
            asset=? AND account=? AND generation=? AND usage=? AND purpose=? AND fragment=?""",
            key,
        ).fetchone()[0]
        if change.expected != head:
            raise HTTPException(409, "该用途已有新评价，请查看最新版本再提交")
        body = {
            **change.model_dump(mode="json"),
            "revision": head + 1,
            "method": "人工评价 v1",
            "factVersion": asset["fact_version"],
            "created": db.execute("SELECT CURRENT_TIMESTAMP").fetchone()[0],
        }
        db.execute(
            "INSERT INTO asset_assessment VALUES(?,?,?,?,?,?,?,?)",
            (*key, head + 1, json.dumps(body, ensure_ascii=False)),
        )
        return {"revision": head + 1}

    return commit(db, asset, change, change, save)


def assessments(db, asset_id, account, generation, *, history=False):
    from . import sku_library as sku

    if account is None or generation is None:
        return []
    asset = sku.allow(db, asset_id, "research", account, whole=False)
    rows = db.execute(
        """SELECT body FROM asset_assessment WHERE asset=? AND account=? AND generation=?
                      ORDER BY rowid DESC""",
        (asset_id, account, generation),
    ).fetchall()
    if not rows:
        return []
    if db.execute(
        "SELECT 1 FROM revoked_fragment WHERE asset=?", (asset_id,)
    ).fetchone():
        return []
    valid = {f["version"] for f in sku.fragments(db, asset_id, "research", account)}
    version = access_version(db, asset)
    result = []
    seen = set()
    for row in rows:
        item = json.loads(row["body"])
        key = (item["usage"], item["purpose"], item["fragment"])
        stale = item["accessVersion"] != version or (
            item["fragment"] is not None and item["fragment"] not in valid
        )
        state = "历史" if key in seen else "待重评" if stale else "有效"
        seen.add(key)
        if state == "有效" or history:
            result.append({**item, "state": state})
    return result


def creative_uses(root, asset_id, account):
    """Read exact creative inputs without holding a second writer lock."""
    path = root / "signals.sqlite3"
    if not account or not path.is_file():
        return []
    result = []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='creative_version'"
        ).fetchone():
            return []
        for vid, number, body in db.execute(
            "SELECT id,number,body FROM creative_version WHERE account=? AND instr(body,?)>0 ORDER BY rowid DESC",
            (account, asset_id),
        ):
            materials = json.loads(body)["materials"]
            sources = [
                ("主素材", materials),
                ("替换封面", materials.get("replacementCover")),
                ("补充图片", materials.get("detailPhoto")),
                ("访谈", materials.get("interview")),
            ]
            crop = (materials.get("photograph") or {}).get("cropFragment")
            if crop and not materials.get("detailPhoto"):
                sources.append(("主图局部", {**materials, "fragment": crop}))
            sources.extend(("视频镜头", f) for f in materials.get("footage", []))
            for role, source in sources:
                if source and source.get("assetId") == asset_id:
                    result.append(
                        {
                            "versionId": vid,
                            "number": number,
                            "role": role,
                            "assetVersion": source.get("assetVersion"),
                            "fragments": [
                                x["version"]
                                for x in source.get("fragments", [])
                                if isinstance(x, dict) and "version" in x
                            ]
                            if role == "访谈"
                            else [source["fragment"]]
                            if role in ("视频镜头", "主图局部")
                            else [],
                        }
                    )
    return result


def lineage(db, asset, account):
    from . import sku_library as sku

    origin = db.execute(
        "SELECT parent_version FROM asset_origin WHERE child=?", (asset["id"],)
    ).fetchone()
    children = []
    for child, parent_version in db.execute(
        """SELECT a.id,o.parent_version FROM asset a
            LEFT JOIN asset_origin o ON o.child=a.id WHERE a.parent=?""",
        (asset["id"],),
    ):
        try:
            item = sku.allow(db, child, "research", account)
        except HTTPException:
            continue
        children.append(
            {
                **{key: item[key] for key in ("id", "name", "version", "transform")},
                "parentVersion": parent_version,
            }
        )
    return {"parentVersion": origin[0] if origin else None, "children": children}
