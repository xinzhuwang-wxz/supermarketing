"""Resumable manifests for the SKU library. Receipts and seal share its transaction."""

from datetime import datetime, timezone
import json
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import asset_knowledge as knowledge


def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS batch_plan(
          batch TEXT PRIMARY KEY REFERENCES batch, owner TEXT, generation INTEGER,
          settings TEXT NOT NULL, evaluation TEXT);
        CREATE TABLE IF NOT EXISTS batch_slot(
          command TEXT PRIMARY KEY, batch TEXT NOT NULL REFERENCES batch_plan,
          name TEXT NOT NULL, fields TEXT NOT NULL, asset TEXT REFERENCES asset);
        CREATE INDEX IF NOT EXISTS slots_by_batch ON batch_slot(batch);
    """)


class Slot(BaseModel):
    id: UUID
    name: str = Field(min_length=1, max_length=500)


class Fields(BaseModel):
    sku: str = Field(min_length=1, max_length=100)
    variant: str = Field(min_length=1, max_length=100)
    source: str = Field(min_length=1, max_length=500)
    use: Literal["production", "research"]
    visibility: Literal["workspace", "accounts"]
    readers: list[UUID] = Field(default_factory=list, max_length=1000)
    parent: str = Field(default="", max_length=100)
    transform: str = Field(default="", max_length=500)


class Settings(BaseModel):
    shoot: str = Field(default="", max_length=50)
    place: str = Field(default="", max_length=200)
    topic: str = Field(default="", max_length=500)
    brief: str = Field(default="", max_length=500)
    terms: str = Field(default="", max_length=500)
    supplement: str = Field(default="", max_length=120)
    target: int = Field(default=0, ge=0, le=10000)


class Manifest(BaseModel):
    accountId: UUID | None
    bindingGeneration: int | None = Field(ge=0)
    batch: str = Field(min_length=1, max_length=120, pattern=r"^[^/\\\x00-\x1f]+$")
    settings: Settings
    fields: Fields
    files: list[Slot] = Field(min_length=1, max_length=1000)


def plan(db, batch):
    return db.execute("SELECT * FROM batch_plan WHERE batch=?", (batch,)).fetchone()


def check_owner(record, owner, generation):
    if (record["owner"], record["generation"]) != (owner, generation):
        raise HTTPException(409, "批次所属账号或绑定代次不符，请核对原账号")


def editable(db, batch, owner, generation):
    from . import sku_library as sku

    record = plan(db, batch)
    if record:
        check_owner(record, owner, generation)
    for (asset,) in db.execute("SELECT id FROM asset WHERE batch=?", (batch,)):
        sku.permitted(db, asset, owner, write=True)


def prepare(db, data, owner, generation):
    from . import sku_library as sku

    batch = data.batch
    fields = data.fields
    if batch.strip() != batch or batch in ("", ".", "..") or not fields.source.strip():
        raise HTTPException(422, "请核对批次名称和来源")
    sku.latest(db, fields.sku, fields.variant)
    if fields.visibility == "accounts" and not owner:
        raise HTTPException(403, "请选择素材所属账号")
    if fields.visibility == "workspace" and fields.readers:
        raise HTTPException(422, "按账号授权时请选择指定账号范围")
    if fields.parent:
        sku.allow(db, fields.parent, fields.use, owner)
    if bool(fields.parent) != bool(fields.transform.strip()):
        raise HTTPException(422, "派生稿必须同时登记原件与变换")
    previous = data.settings.supplement
    if previous:
        if not db.execute(
            "SELECT 1 FROM batch WHERE id=? AND sealed=1", (previous,)
        ).fetchone():
            raise HTTPException(409, "请先核对已封口的原批次")
        editable(db, previous, owner, generation)
    existing = db.execute("SELECT sealed FROM batch WHERE id=?", (batch,)).fetchone()
    if existing and existing[0]:
        raise HTTPException(409, "批次已封口，请改用新批次并选择补件来源")
    record = plan(db, batch)
    if record:
        check_owner(record, owner, generation)
        if (
            data.settings != Settings()
            and data.settings != Settings.model_validate_json(record["settings"])
        ):
            raise HTTPException(409, "拍摄条件已登记，追加文件请沿用原条件或新建批次")
    else:
        if existing:
            editable(db, batch, owner, generation)
        else:
            db.execute("INSERT INTO batch(id) VALUES(?)", (batch,))
        db.execute(
            "INSERT INTO batch_plan VALUES(?,?,?,?,NULL)",
            (batch, owner, generation, data.settings.model_dump_json()),
        )
        # Old open batches can be extended without rewriting historical upload receipts.
        for item in db.execute("SELECT id,name FROM asset WHERE batch=?", (batch,)):
            db.execute(
                "INSERT INTO batch_slot VALUES(?,?,?,?,?)",
                (str(uuid4()), batch, item["name"], "{}", item["id"]),
            )
    serialized = fields.model_dump_json()
    for file in data.files:
        command = str(file.id)
        inserted = db.execute(
            "INSERT OR IGNORE INTO batch_slot VALUES(?,?,?,?,NULL)",
            (command, batch, file.name, serialized),
        )
        if not inserted.rowcount:
            slot = db.execute(
                "SELECT * FROM batch_slot WHERE command=?", (command,)
            ).fetchone()
            if (slot["batch"], slot["name"], slot["fields"]) != (
                batch,
                file.name,
                serialized,
            ):
                raise HTTPException(409, "该上传操作已登记其他文件")
        elif db.execute(
            "SELECT 1 FROM asset_command WHERE id=?", (command,)
        ).fetchone():
            raise HTTPException(409, "该上传操作已有回执")
    return {"batch": batch}


def check_slot(db, batch, command, owner, generation, fields):
    record = plan(db, batch)
    slot = db.execute(
        "SELECT * FROM batch_slot WHERE command=?", (str(command),)
    ).fetchone()
    if record and not slot:
        # A command completed before this batch first acquired a manifest.
        prior = db.execute(
            "SELECT receipt FROM asset_command WHERE id=?", (str(command),)
        ).fetchone()
        if (
            prior
            and db.execute(
                "SELECT 1 FROM asset WHERE batch=? AND id=?",
                (batch, json.loads(prior["receipt"]).get("id")),
            ).fetchone()
        ):
            return False
    if not record and not slot:
        return False
    if not slot or slot["batch"] != batch:
        raise HTTPException(409, "请使用批次清单中的原上传操作")
    check_owner(record, owner, generation)
    saved = json.loads(slot["fields"])
    saved["readers"] = sorted(set(saved["readers"]))
    if saved != fields:
        raise HTTPException(409, "清单与上传条件不符，请重新核对")
    if (
        not slot["asset"]
        and db.execute("SELECT sealed FROM batch WHERE id=?", (batch,)).fetchone()[0]
    ):
        raise HTTPException(409, "原批次已封口，请另建补件批次")
    return True


def progress(db, record):
    slots = list(
        db.execute(
            "SELECT s.*,a.digest FROM batch_slot s LEFT JOIN asset a ON a.id=s.asset WHERE s.batch=? ORDER BY s.rowid",
            (record["batch"],),
        )
    )
    pending = [
        {"id": s["command"], "name": s["name"], "fields": json.loads(s["fields"])}
        for s in slots
        if not s["asset"]
    ]
    received = {s["digest"] for s in slots if s["asset"]}
    settings = json.loads(record["settings"])
    return {
        "settings": settings,
        "pending": pending,
        "unique": len(received),
        "total": len(slots),
        "revision": knowledge.digest([(s["command"], s["asset"]) for s in slots]),
        "evaluation": json.loads(record["evaluation"])
        if record["evaluation"]
        else None,
    }


def batches(db, visible, owner, generation):
    result = []
    for row in db.execute(
        "SELECT b.*,e.id event FROM batch b LEFT JOIN event e ON b.id=e.batch ORDER BY b.rowid DESC"
    ):
        batch = row["id"]
        record = plan(db, batch)
        if record and (record["owner"], record["generation"]) == (owner, generation):
            result.append({**row, "manifest": progress(db, record)})
        elif batch in visible:
            result.append(dict(row))
    return result


def seal(db, batch, owner, generation, revision=None, partial=False, automatic=False):
    from . import sku_library as sku

    row = sku.row(db, "SELECT sealed FROM batch WHERE id=?", (batch,), "批次不存在")
    editable(db, batch, owner, generation)
    if row["sealed"]:
        return dict(
            db.execute("SELECT * FROM event WHERE batch=?", (batch,)).fetchone()
        )
    record = plan(db, batch)
    if record:
        status = progress(db, record)
        target = status["settings"]["target"]
        missing = max(len(status["pending"]), target - status["unique"])
        if automatic and (not target or missing):
            return
        if not automatic and status["revision"] != revision:
            raise HTTPException(409, "批次清单已变化，请刷新再确认封口")
        if not status["unique"] or (missing and not partial):
            raise HTTPException(409, "清单尚未收齐，请补齐或确认部分封口")
        production = set()
        for (item,) in db.execute("SELECT id FROM asset WHERE batch=?", (batch,)):
            try:
                production.add(sku.allow(db, item, "production", owner)["digest"])
            except HTTPException as exc:
                if exc.status_code not in (403, 409):
                    raise
        evaluation = {
            "missing": missing,
            "production": len(production),
            "next": "补齐缺件后重新评估"
            if missing
            else "核对片段后评估制作角度"
            if production
            else "先研究素材，核对制作授权",
        }
        db.execute(
            "UPDATE batch_plan SET evaluation=? WHERE batch=?",
            (json.dumps(evaluation), batch),
        )
    db.execute("UPDATE batch SET sealed=1 WHERE id=?", (batch,))
    event = str(uuid4())
    db.execute(
        "INSERT INTO event VALUES(?,?,?)", (event, batch, "material-batch.sealed")
    )
    db.execute(
        "INSERT INTO event_clock VALUES(?,?)",
        (event, datetime.now(timezone.utc).isoformat()),
    )
    return dict(db.execute("SELECT * FROM event WHERE batch=?", (batch,)).fetchone())


def received(db, command, asset, batch, owner, generation):
    updated = db.execute(
        "UPDATE batch_slot SET asset=? WHERE command=? AND asset IS NULL",
        (asset, str(command)),
    )
    if (
        updated.rowcount
        and Settings.model_validate_json(plan(db, batch)["settings"]).target
    ):
        pending = db.execute(
            "SELECT 1 FROM batch_slot WHERE batch=? AND asset IS NULL LIMIT 1", (batch,)
        ).fetchone()
        if not pending:
            seal(db, batch, owner, generation, automatic=True)
