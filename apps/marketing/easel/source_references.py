"""Resolve marketing inputs from already visible originals, without collecting again."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field


class Reference(BaseModel):
    followOriginal: bool = Field(default=False, strict=True)
    source: Literal["trend", "rss", "radar", "batch", "idea"]
    objectId: str = Field(min_length=1, max_length=512)
    producer: str = Field(default="", max_length=256)
    snapshot: str | None = Field(default=None, max_length=128)
    accountId: str
    bindingGeneration: int = Field(ge=0, strict=True)


def fingerprint(*parts):
    return sha256(
        json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def routes(router, database, ideas, active, context, sources, trend_snapshot, continue_batch):
    from .marketing_signals import (
        _campaign_scope,
        signal_owners,
        stored_signal_revision,
    )

    def lookup(kind, producer, identity, viewer, request):
        if kind in ("rss", "trend"):
            for group in trend_snapshot(request) if trend_snapshot else []:
                if group["platform"] != producer or (group["type"] == "rss") != (
                    kind == "rss"
                ):
                    continue
                for entry in group["items"]:
                    if fingerprint(entry["id"]) != identity:
                        continue
                    return dict(
                        observed=entry.get("published_at") or group["fetched_at"],
                        fetched=group["fetched_at"],
                        stale=not group["ok"] or group["stale"],
                        digest=fingerprint(
                            entry["title"], entry["url"], entry.get("published_at")
                        ),
                        evidence="本机授权热点"
                        if group["local_only"]
                        else entry["title"],
                        description="热点来源 / " + group["label"],
                        href="#/trends",
                        url=entry["url"],
                    )
        elif kind == "idea":
            for idea in ideas():
                if (
                    fingerprint(idea["id"]) == identity
                    and (idea.get("accountId") or None) == viewer
                ):
                    version = idea.get("revision", 1)
                    return dict(
                        observed=datetime.fromtimestamp(
                            idea["created"], timezone.utc
                        ).isoformat(),
                        digest=fingerprint(version, idea["title"], idea.get("note")),
                        evidence=idea["title"][:500],
                        description=f"已存选题 v{version} · 分析结论待核实",
                        idea=idea["id"],
                        href="#/ideas",
                    )
        else:
            rows = sources(viewer, context(viewer)[1] if viewer else None)
            if kind == "radar":
                for row in rows["radar"]:
                    if fingerprint(row["id"]) == identity:
                        return dict(
                            observed=row["observed"],
                            digest=fingerprint(
                                row["evidence"], row["title"], row["observed"]
                            ),
                            evidence=row["title"][:500] or "雷达评论线索",
                            description="已授权雷达观察 · 评论内容请查原记录",
                            href="#/leadRadar",
                            url=row.get("url"),
                        )
            if kind == "batch":
                for row in rows["batches"]:
                    if fingerprint(row["id"]) == identity:
                        return dict(
                            observed=row["observed"],
                            digest=fingerprint(row["id"], row["batch"]),
                            evidence=row["batch"],
                            description="已封口素材批次 / " + row["id"],
                            href="#/outputs",
                        )
        return None

    def scope(db, viewer, signal):
        if signal["campaign"] in _campaign_scope(db, ideas, viewer)[0] or signal_owners(
            db
        ).get(signal["id"], context(viewer)) != context(viewer):
            raise HTTPException(404, "当前范围没有该信号")

    def now():
        return datetime.now(timezone.utc).isoformat()

    def record(db, viewer, request, kind, producer, identity, key, snapshot=None):
        current = lookup(kind, producer, identity, viewer, request)
        if (
            not current
            or current.get("stale")
            or snapshot
            and snapshot != current.get("fetched")
        ):
            raise HTTPException(
                409, "来源已变化、过期或不在当前可见范围，请返回来源核对最新快照"
            )
        source = "import" if kind == "idea" else kind
        signal = db.execute(
            "SELECT * FROM signal WHERE source=? AND key=?", (source, key)
        ).fetchone()
        sid = signal["id"] if signal else str(uuid4())
        old = db.execute(
            "SELECT * FROM source_reference WHERE signal=?", (sid,)
        ).fetchone()
        stamp = now()
        if signal:
            scope(db, viewer, signal)
        else:
            db.execute(
                "INSERT INTO signal VALUES(?,?,?,NULL,NULL,?)",
                (sid, source, key, str(uuid4())),
            )
            if viewer and kind != "batch":
                db.execute(
                    "INSERT INTO signal_owner VALUES(?,?,?)", (sid, *context(viewer))
                )
        version = db.execute(
            "SELECT COALESCE(MAX(ordinal),0) FROM revision WHERE signal=?", (sid,)
        ).fetchone()[0]
        repeated = bool(old and old["digest"] == current["digest"])
        if not repeated:
            version += 1
            body = stored_signal_revision(
                dict(
                    source=source,
                    key=key,
                    revision=version,
                    purpose="research",
                    evidence=current["evidence"],
                    sourceDescription=current["description"],
                    gap="",
                    counterexample="",
                    observed=current["observed"],
                    referenceType=kind,
                    producer=producer,
                    fetched=current.get("fetched"),
                    referenceVersion=current["digest"],
                )
            )
            db.execute(
                "INSERT INTO revision VALUES(?,?,?,?)",
                (sid, version, json.dumps(body, ensure_ascii=False), stamp),
            )
        db.execute(
            "INSERT OR REPLACE INTO source_reference VALUES(?,?,?,?,?,?,?)",
            (
                sid,
                kind,
                producer,
                identity,
                current["digest"],
                current.get("fetched"),
                stamp,
            ),
        )
        return {"id": sid, "revision": version, "duplicate": repeated}

    @router.post("/references")
    def reference(body: Reference, request: Request):
        viewer = active(request)
        if (body.accountId or None, body.bindingGeneration) != context(viewer):
            raise HTTPException(409, "账号或绑定已变化，请回到原来源")
        identity = fingerprint(body.objectId)
        producer = body.producer if body.source in ("rss", "trend") else ""
        key = (
            body.objectId
            if body.source == "batch"
            else "ref:" + fingerprint(body.source, producer, identity, context(viewer))
        )
        with database() as db:
            receipt = record(
                db, viewer, request, body.source, producer, identity, key, body.snapshot
            )
            if body.followOriginal:
                if body.source != "batch":
                    raise HTTPException(422, "仅补件可沿原批次登记")
                continue_batch(db,viewer,key,receipt["id"])
            return receipt

    @router.get("/{sid}/source")
    def check(sid: UUID, request: Request):
        viewer = active(request)
        with database() as db:
            signal = db.execute(
                """SELECT s.*,r.kind,r.producer,r.identity,r.digest,r.fetched,r.checked
                FROM signal s JOIN source_reference r ON s.id=r.signal WHERE s.id=?""",
                (str(sid),),
            ).fetchone()
            if not signal:
                raise HTTPException(404, "未登记来源引用")
            scope(db, viewer, signal)
        current = lookup(
            signal["kind"], signal["producer"], signal["identity"], viewer, request
        )
        state = (
            "missing"
            if not current
            else "stale"
            if current.get("stale")
            else "changed"
            if current["digest"] != signal["digest"]
            else "current"
        )
        return {
            "state": state,
            "checked": now(),
            "registered": signal["checked"],
            "fetched": (current or {}).get("fetched"),
            "href": (current or {}).get("href"),
            "idea": (current or {}).get("idea"),
            "url": current.get("url") if state == "current" else None,
        }

    @router.post("/{sid}/refresh")
    def refresh(sid: UUID, request: Request, body: dict):
        viewer = active(request)
        if (body.get("accountId"), body.get("bindingGeneration")) != (
            viewer or "",
            context(viewer)[1],
        ):
            raise HTTPException(409, "账号或绑定已变化，请回到原来源")
        with database() as db:
            signal = db.execute(
                """SELECT s.*,r.kind,r.producer,r.identity FROM signal s
                     JOIN source_reference r ON s.id=r.signal WHERE s.id=?""",
                (str(sid),),
            ).fetchone()
            if not signal:
                raise HTTPException(404, "未登记来源引用")
            scope(db, viewer, signal)
            return record(
                db,
                viewer,
                request,
                signal["kind"],
                signal["producer"],
                signal["identity"],
                signal["key"],
            )
