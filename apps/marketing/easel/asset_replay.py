"""Freeze and check local analysis tasks without invoking a workflow or provider."""

import json
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import asset_knowledge as knowledge, asset_media, asset_search
from .shared_objects import load_blob


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assetId: UUID
    assetVersion: int = Field(ge=1)
    accessVersion: str
    split: Literal["development", "selection", "holdout"]


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    commandId: UUID
    accountId: UUID
    bindingGeneration: int = Field(ge=0)
    items: list[Item] = Field(min_length=3, max_length=16)


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS asset_replay(
        command TEXT PRIMARY KEY, account TEXT, generation INTEGER,
        signature TEXT, frozen TEXT, report TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)""")


def freeze(db, account, plan):
    from . import sku_library as sku

    if len({i.split for i in plan.items}) != 3:
        raise HTTPException(422, "开发、选择和留出集均需独立案例")
    seen = set()
    records = []
    for item in plan.items:
        key = str(item.assetId)
        asset = sku.allow(db, key, "research", account)
        if asset["version"] != item.assetVersion or knowledge.access_version(db, asset) != item.accessVersion:
            raise HTTPException(409, "原件版本或权限已变化，请重新选择")
        ancestor = asset
        while ancestor:
            if ancestor["digest"] in seen:
                raise HTTPException(409, "样本重用同一原件或派生链，请独立取样")
            seen.add(ancestor["digest"])
            ancestor = sku.current(db, ancestor["parent"]) if ancestor["parent"] else None
        measurement = asset_media.measurement(db, asset["digest"])
        failure = None if measurement else asset_media.failure(db, key)
        if not measurement and not failure:
            raise HTTPException(409, "请先完成原件分析，再冻结实际结果")
        marks = sku.fragments(db, key, "research", account)
        corrections = [m["version"] for m in marks if m.get("supersedes")]
        boundary = any(
            m.get("seconds") and measurement and m["seconds"][1] == measurement.get("duration")
            for m in marks
        )
        expected = {"error": failure} if failure else {
            k: v for k, v in measurement.items() if k not in ("id", "summary")
        }
        records.append(dict(
            **item.model_dump(mode="json"), inputDigest=asset["digest"], expected=knowledge.digest(expected),
            kind="解码失败" if failure else "人工纠正" if corrections else "时长边界" if boundary else "成功",
            corrections=corrections, marks=asset_search.version(db, asset)["digest"],
            analysisId=measurement["id"] if measurement else None,
        ))
    return dict(spec=asset_media.SPEC, model=asset_media.MODEL, parameters=asset_media.PARAMETERS, records=records)


def replay(directory, request, plan):
    key = str(plan.commandId)
    signature = knowledge.digest(plan.model_dump())
    with knowledge.scope(directory, request, plan) as (db, account, generation):
        frozen = freeze(db, account, plan)
        encoded = json.dumps(frozen, sort_keys=True)
        old = db.execute("SELECT * FROM asset_replay WHERE command=?", (key,)).fetchone()
        if old:
            if old["signature"] != signature or old["frozen"] != encoded:
                raise HTTPException(409, "已冻结的样本、授权或方法已变化，请另开一轮")
            if old["report"]:
                return json.loads(old["report"])
        else:
            db.execute(
                "INSERT INTO asset_replay VALUES(?,?,?,?,?,NULL,CURRENT_TIMESTAMP)",
                (key, account, generation, signature, encoded),
            )
    # Read at most one original at a time and release the write lock before probing.
    rows = []
    for record in frozen["records"]:
        with knowledge.scope(directory, request, plan) as (db, account, generation):
            from . import sku_library as sku

            asset = sku.allow(db, record["assetId"], "research", account)
            if knowledge.access_version(db, asset) != record["accessVersion"] or asset["digest"] != record["inputDigest"]:
                raise HTTPException(409, "重放期间素材或权限已变化")
            content = load_blob(db, "blob", asset["digest"])
        try:
            output = asset_media.analyze(content)
        except HTTPException as error:
            if error.status_code != 422:
                raise
            output = {"error": error.detail}
        actual = knowledge.digest(output)
        rows.append(dict(**record, actual=actual, matched=actual == record["expected"]))
    report = dict(commandId=key, spec=frozen["spec"], model=frozen["model"], fingerprint=knowledge.digest(frozen),
                  rows=rows, matched=all(row["matched"] for row in rows))
    with knowledge.scope(directory, request, plan) as (db, account, generation):
        if freeze(db, account, plan) != frozen:
            raise HTTPException(409, "重放期间标注或分析记录发生变化")
        db.execute("UPDATE asset_replay SET report=? WHERE command=? AND report IS NULL",
                   (json.dumps(report), key))
        return json.loads(db.execute("SELECT report FROM asset_replay WHERE command=?", (key,)).fetchone()[0])


def recent(db, account, generation):
    if not account:
        return []
    # Never return names, hashes or labels from a prior grant.
    result = []
    for key, created, body in db.execute(
        """SELECT command,created,report FROM asset_replay WHERE account=? AND generation=?
        AND report IS NOT NULL ORDER BY rowid DESC LIMIT 8""", (account, generation)
    ):
        data = json.loads(body)
        result.append(dict(commandId=key, created=created, matched=data["matched"], count=len(data["rows"])))
    return result
