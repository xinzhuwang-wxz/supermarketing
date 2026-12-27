"""Revisioned physical resources in the same transaction as capture reservations."""

from datetime import datetime, timezone
import json
from typing import Literal
from unicodedata import normalize
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, Field, ConfigDict


class Resource(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    commandId: UUID
    id: UUID | None = None
    revision: int = Field(ge=0, strict=True)
    kind: Literal["sample", "person", "place", "equipment", "prop"]
    name: str = Field(min_length=1, max_length=160)
    owner: str = Field(min_length=1, max_length=160)
    location: str = Field(min_length=1, max_length=300)
    source: str = Field(min_length=1, max_length=500)
    conditions: str = Field(default="", max_length=1000)
    state: Literal["available", "pending", "disabled"]
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    capacity: int = Field(ge=1, le=10000, strict=True)
    sku: str = Field(default="", max_length=500)
    variant: str = Field(default="", max_length=500)


class Use(BaseModel):
    id: UUID
    revision: int = Field(ge=1, strict=True)
    quantity: int = Field(default=1, ge=1, le=10000, strict=True)


SCHEMA = """
CREATE TABLE IF NOT EXISTS resource(id TEXT PRIMARY KEY,kind TEXT,identity TEXT,revision INTEGER,
    UNIQUE(kind,identity));
CREATE TABLE IF NOT EXISTS resource_version(id TEXT,revision INTEGER,body TEXT,PRIMARY KEY(id,revision));
CREATE TABLE IF NOT EXISTS resource_use(shot TEXT,id TEXT,revision INTEGER,quantity INTEGER,PRIMARY KEY(shot,id));
CREATE INDEX IF NOT EXISTS reserved_resource ON resource_use(id);
"""


def identity(name):
    return " ".join(normalize("NFKC", name).casefold().split())


def now():
    return datetime.now(timezone.utc).isoformat()


def present(body):
    expired = body.get("end") and body["end"] <= now()
    return {**body, "availability": "expired" if expired else body["state"]}


def change_resource(store, req):
    def change(db):
        if req.state == "available" and (not req.start or not req.end):
            raise HTTPException(422, "可用资源须确认开始与结束时间")
        if req.start and req.end and req.start >= req.end:
            raise HTTPException(422, "可用窗口结束须晚于开始")
        if bool(req.sku) != bool(req.variant):
            raise HTTPException(422, "请一并指定商品和变体")
        if req.kind == "sample" and not req.sku:
            raise HTTPException(422, "请指定样品对应的商品和变体")
        if req.sku:
            store.references(req.sku, req.variant)
        rid = str(req.id or uuid4())
        key = identity(req.name)
        if req.id:
            current = db.execute("SELECT * FROM resource WHERE id=?", (rid,)).fetchone()
            if not current or current["revision"] != req.revision:
                raise HTTPException(409, "资源已更新，请刷新资料")
            if (current["kind"], current["identity"]) != (req.kind, key):
                raise HTTPException(409, "实例标识和类型不允许修改，请单独登记其他资源")
        else:
            if (
                req.revision
                or db.execute(
                    "SELECT 1 FROM resource WHERE kind=? AND identity=?",
                    (req.kind, key),
                ).fetchone()
            ):
                raise HTTPException(409, "已有同类型实例，请从目录更新原资源")
            db.execute("INSERT INTO resource VALUES(?,?,?,0)", (rid, req.kind, key))
        body = req.model_dump(mode="json", exclude={"commandId"})
        body.update(id=rid, revision=req.revision + 1, recordedAt=now())
        for field in ("start", "end"):
            value = getattr(req, field)
            body[field] = value.astimezone(timezone.utc).isoformat() if value else None
        db.execute("UPDATE resource SET revision=? WHERE id=?", (body["revision"], rid))
        db.execute(
            "INSERT INTO resource_version VALUES(?,?,?)",
            (rid, body["revision"], json.dumps(body)),
        )
        return present(body)

    return store.execute("resource", req, change)


def catalogue(db):
    result = []
    for row in db.execute("SELECT * FROM resource ORDER BY rowid DESC"):
        versions = [
            json.loads(v[0])
            for v in db.execute(
                "SELECT body FROM resource_version WHERE id=? ORDER BY revision DESC",
                (row["id"],),
            )
        ]
        reservations = [
            dict(v)
            for v in db.execute(
                """SELECT b.shot,b.start,b.end,u.quantity,u.revision
            FROM resource_use u JOIN booking b ON b.shot=u.shot
            WHERE u.id=? AND b.status='reserved' AND b.end>? ORDER BY b.start""",
                (row["id"], now()),
            )
        ]
        result.append(
            {
                **present(versions[0]),
                "history": versions[1:],
                "reservations": reservations,
            }
        )
    return result


def held(db, sid):
    return [
        {
            **present(json.loads(r["body"])),
            "quantity": r["quantity"],
            "current": r["current"],
        }
        for r in db.execute(
            """SELECT v.body,u.quantity,r.revision AS current
                FROM resource_use u JOIN resource r ON r.id=u.id
                JOIN resource_version v ON v.id=u.id AND v.revision=u.revision WHERE u.shot=?""",
            (sid,),
        )
    ]


def reserve(db, shot, uses, start, end, names):
    sid = shot["shotId"]
    if len({u.id for u in uses}) != len(uses):
        raise HTTPException(422, "同一资源请合并填写数量")
    selected = {}
    for use in uses:
        rid = str(use.id)
        row = db.execute(
            """SELECT body FROM resource_version v JOIN resource r ON r.id=v.id
                         AND r.revision=v.revision WHERE r.id=? AND v.revision=?""",
            (rid, use.revision),
        ).fetchone()
        if not row:
            raise HTTPException(409, "资源条件已变化，请刷新并重新核对")
        item = present(json.loads(row[0]))
        kind = item["kind"]
        if kind in names:
            if kind in selected:
                raise HTTPException(422, "请各选一个主样品、人员和场地")
            names[kind] = item["name"]
            selected[kind] = rid
        if item["sku"] and (item["sku"], item["variant"]) != (
            shot["sku"],
            shot["variant"],
        ):
            raise HTTPException(409, "所选资源与镜头商品变体不符")
        if (
            item["availability"] != "available"
            or not item["start"] <= start < end <= item["end"]
            or start < now()
        ):
            raise HTTPException(409, item["name"] + " 未确认可用或超出有效时段")
        events = []
        for other in db.execute(
            """SELECT b.start,b.end,u.quantity FROM resource_use u
                JOIN booking b ON b.shot=u.shot WHERE u.id=? AND u.shot<>? AND b.status='reserved'
                AND b.start<? AND b.end>?""",
            (rid, sid, end, start),
        ):
            events.extend(
                [(max(start, other[0]), other[2]), (min(end, other[1]), -other[2])]
            )
        occupied = use.quantity
        if occupied > item["capacity"]:
            raise HTTPException(409, item["name"] + " 超出登记容量")
        for _, delta in sorted(events):
            occupied += delta
            if occupied > item["capacity"]:
                raise HTTPException(409, item["name"] + " 时段冲突，剩余容量不足")
        db.execute(
            "INSERT INTO resource_use VALUES(?,?,?,?)",
            (sid, rid, use.revision, use.quantity),
        )
    # Legacy free-text bookings cannot bypass a registered instance or overlap it.
    for kind, name in names.items():
        if (
            kind not in selected
            and db.execute(
                "SELECT 1 FROM resource WHERE kind=? AND identity=?",
                (kind, identity(name)),
            ).fetchone()
        ):
            raise HTTPException(409, "已登记的资源须从目录选择并核对版本")
    for row in db.execute(
        """SELECT * FROM booking WHERE shot<>? AND status='reserved' AND start<? AND end>?""",
        (sid, end, start),
    ):
        for kind, name in names.items():
            if identity(name) == identity(row[kind]) and not (
                kind in selected
                and db.execute(
                    "SELECT 1 FROM resource_use WHERE shot=? AND id=?",
                    (row["shot"], selected[kind]),
                ).fetchone()
            ):
                raise HTTPException(409, f"{name} 时段冲突，镜头 {row['shot']}")
