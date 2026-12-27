"""Compare authorized material. Index hits give no rights to adopt or publish a file."""

from collections import OrderedDict
from dataclasses import dataclass, replace
import sqlite3
from threading import BoundedSemaphore, Lock
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import asset_knowledge as knowledge, asset_neighbors, asset_picture, sku_library as sku
from .read_ledger import ledger
from .shared_objects import load_blob

PAGE = 24
_PICTURES = OrderedDict()
_CACHE_LOCK = Lock()
_DECODE = BoundedSemaphore(2)


class Comparison(BaseModel):
    """An optimistic version check for an explicit choice. It never authorizes a read."""

    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["picture", "evidence"]
    usage: Literal["research", "production"]
    method: str = Field(min_length=1, max_length=120)
    sourceFragment: int | None = Field(ge=1)
    digest: str = Field(pattern="^[0-9a-f]{64}$")


@dataclass(frozen=True)
class Query:
    asset: str
    version: int
    access: str
    viewer: str | None
    generation: int | None
    mode: str
    usage: str
    same_variant: bool
    fragment: int | None = None
    cursor: str = ""

    @property
    def method(self):
        return asset_picture.METHOD if self.mode == "picture" else asset_neighbors.METHOD


def _entry(db, key, query, *, source=False):
    # The original can be a research reference even when looking for production alternatives.
    usage = "research" if source else query.usage
    asset = sku.allow(db, key, usage, query.viewer)
    access = knowledge.access_version(db, asset)
    if source and (query.version != asset["version"] or query.access != access):
        raise HTTPException(409, "原素材或使用权已更新，请重新打开素材")
    if query.mode == "picture" and not asset["mime"].startswith("image/"):
        raise HTTPException(422, "按画面比较需要静态图片")
    entry = {
        "id": key, "name": asset["name"], "mime": asset["mime"], "sku": asset["sku"], "batch": asset["batch"],
        "variant": asset["variant"], "use": sku.effective_asset(db, asset, query.viewer)["use"],
        "assetVersion": asset["version"], "accessVersion": access, "digest": asset["digest"],
    }
    if query.mode == "evidence":
        entries = sku.fragments(db, key, usage, query.viewer)
        if source and query.fragment is not None and not any(row["version"] == query.fragment for row in entries):
            raise HTTPException(409, "选中的标注已更正或撤回，请重新选择")
        entry["fragments"] = entries
        # No operator notes, evidence text or other accounts' evaluations enter the vectors.
        entry["assessments"] = [
            {k: row[k] for k in ("purpose", "decision", "fragment", "revision")}
            for row in knowledge.assessments(db, key, query.viewer, query.generation)
            if row["usage"] == query.usage
        ]
    return entry


def _batch(path, query):
    with ledger(path, "asset") as db:
        if db is None:
            raise HTTPException(404, "请先在素材库登记原件")
        seed = _entry(db, query.asset, query, source=True)
        start = knowledge.digest([query.method, query.viewer, query.generation, query.usage,
                                  query.same_variant, query.fragment, seed])
        mark, reached = start, not query.cursor
        group = []
        # Cursor continuity follows the authorized order, not positions in a private global list.
        for row in db.execute("""SELECT id FROM asset WHERE id<>? AND NOT revoked
                AND (?=0 OR sku=?) AND (?=0 OR mime LIKE 'image/%') ORDER BY rowid DESC""",
                              (query.asset, query.same_variant, seed["sku"], query.mode == "picture")):
            try:
                item = _entry(db, row["id"], query)
            except HTTPException as error:
                if error.status_code not in (403, 404, 409, 422):
                    raise
                continue
            if query.same_variant and item["variant"] != seed["variant"]:
                continue
            if query.mode == "evidence" and not (item["fragments"] or item["assessments"]):
                continue
            if reached and len(group) == PAGE:
                return seed, group, mark
            mark = knowledge.digest([mark, item])
            if reached:
                group.append(item)
            elif mark == query.cursor:
                reached = True
        if not reached:
            raise HTTPException(409, "可用素材或比较条件已变化，请从第一组重新比较")
        return seed, group, None


def _bytes(path, item, query):
    # Never hold a transaction while decoding. A warm index cannot bypass a missing file.
    with ledger(path, "asset") as db:
        if db is None:
            raise HTTPException(409, "素材库已变化，请重新打开")
        usage = "research" if item["id"] == query.asset else query.usage
        row = sku.allow(db, item["id"], usage, query.viewer)
        if (item["accessVersion"] != knowledge.access_version(db, row)
                or item["digest"] != row["digest"]):
            raise HTTPException(409, "素材版本或权限已变化，请重新比较")
        if row["parent"]:
            sku.verify_source_bytes(db, sku.current(db, row["parent"]))
        return load_blob(db, "blob", row["digest"])


def thumbnail(root, query, selection):
    """Render one visible match on demand. Re-check live grants before returning the preview."""
    scope = (query.viewer, query.generation) if query.viewer else None
    if (not query.viewer and query.generation is not None) or selection() != scope:
        raise HTTPException(409, "当前账号已改变，请重新打开原件")
    path = root / "sku-library.sqlite3"
    if not _DECODE.acquire(timeout=2):
        raise HTTPException(429, "图片比较繁忙，请稍后再试")
    try:
        with ledger(path, "asset") as db:
            if db is None:
                raise HTTPException(404, "未找到原件")
            item = _entry(db, query.asset, query, source=True)
        result = asset_picture.thumbnail(_bytes(path, item, query))
        with ledger(path, "asset") as db:
            if db is None or _entry(db, query.asset, query, source=True) != item or selection() != scope:
                raise HTTPException(409, "素材或绑定已改变，请重新比较")
        return result
    except (sqlite3.Error, ValueError, OSError, TypeError, KeyError):
        raise HTTPException(409, "无法读取当前素材缩略图") from None
    finally:
        _DECODE.release()


def _picture(path, item, query):
    data = _bytes(path, item, query)
    cache_key = (query.method, item["digest"])
    with _CACHE_LOCK:
        cached = _PICTURES.get(cache_key)
        if cached is not None:
            _PICTURES.move_to_end(cache_key)
            return cached
    feature = asset_picture.describe(data)
    with _CACHE_LOCK:
        _PICTURES[cache_key] = feature
        if len(_PICTURES) > 512:
            _PICTURES.popitem(last=False)
    return feature


def _match_pictures(path, seed, group, query):
    if not _DECODE.acquire(timeout=2):
        raise HTTPException(429, "另有图片正在比较，请稍后再试")
    try:
        try:
            original = _picture(path, seed, query)
        except ValueError:
            raise HTTPException(422, "原图无法比较，请检查静态图片或改用标注与用途") from None
        hits, skipped = [], 0
        for item in group:
            try:
                picture = _picture(path, item, query)
            except (ValueError, OSError, HTTPException):
                skipped += 1
                continue
            scores = asset_picture.compare(original, picture)
            if scores["score"] >= 0.8 or (scores["colors"] >= 0.93 and scores["score"] >= 0.35):
                hits.append(dict(id=item["id"], fragment=None, exactBytes=seed["digest"] == item["digest"],
                                 **{k: round(v, 6) for k, v in scores.items()}))
        hits.sort(key=lambda x: (-x["score"], not x["exactBytes"], x["id"]))
        return hits, skipped
    finally:
        _DECODE.release()


def _basis(item, fragment):
    """A human chose this pair. A new unrelated label should not invalidate that choice."""
    facts = {k:item[k] for k in ("id", "assetVersion", "accessVersion", "digest", "use")}
    if "fragments" in item:
        facts["fragments"] = [r for r in item["fragments"] if r["version"] == fragment]
        facts["assessments"] = [r for r in item["assessments"] if r["fragment"] in (None, fragment)]
    return facts


def _marker(query, seed, item, fragment):
    fields = dict(method=query.method, mode=query.mode, usage=query.usage, sourceFragment=query.fragment)
    return {**fields, "digest": knowledge.digest(
        [fields, query.viewer, query.generation, _basis(seed, query.fragment), _basis(item, fragment), fragment]
    )}


def confirm(db, account, generation, source, target, fragment, comparison):
    """Re-resolve the inputs under the caller's transaction, including the annotation revisions."""
    current = sku.allow(db, source, comparison["usage"], account)
    query = Query(source, current["version"], knowledge.access_version(db, current), account,
                  generation, comparison["mode"], comparison["usage"], False, comparison["sourceFragment"])
    if query.mode == "picture" and (fragment is not None or query.fragment is not None):
        raise HTTPException(409, "画面比较只适用于整张图片，请重新选择")
    seed = _entry(db, source, query, source=True)
    item = _entry(db, target, query)
    if _marker(query, seed, item, fragment) != comparison:
        raise HTTPException(409, "相近素材的版本、依据或权限已经改变，请重新比较")
    if query.mode == "evidence":
        hits = asset_neighbors.rank(_basis(seed, query.fragment), [_basis(item, fragment)], fragment=query.fragment)
        if not hits or hits[0]["fragment"] != fragment:
            raise HTTPException(409, "标注或用途不再匹配，请重新比较")
    return dict(assetId=target, sourceAsset=source, fragment=fragment, **comparison)


def _result(query, seed, item, hit):
    matched = replace(query, fragment=hit.get("sourceFragment", query.fragment))
    row = {key: value for key, value in item.items() if key not in {"digest", "fragments", "assessments"}}
    if hit["fragment"] is not None:
        fragment = next(f for f in item["fragments"] if f["version"] == hit["fragment"])
        row["position"] = dict(region=fragment.get("region"), seconds=fragment.get("seconds"),
                               text=fragment["text"][:140])
    return {**row, **hit, "comparison": _marker(matched, seed, item, hit["fragment"])}


def compare(root, query: Query, selection):
    """Read, rank outside the ledger, then verify the same page and authority before return."""
    if query.mode not in {"picture", "evidence"} or query.usage not in {"research", "production"}:
        raise HTTPException(422, "请选择有效的比较方法和使用范围")
    if query.mode == "picture" and query.fragment is not None:
        raise HTTPException(422, "画面比较使用整张图片，比较片段请切换至标注")
    scope = (query.viewer, query.generation) if query.viewer else None
    if (not query.viewer and query.generation is not None) or selection() != scope:
        raise HTTPException(409, "账号或绑定已变化，请重新查看素材")
    path = root / "sku-library.sqlite3"
    try:
        seed, group, cursor = _batch(path, query)
        reason = ""
        if query.mode == "picture":
            hits, skipped = _match_pictures(path, seed, group, query)
        else:
            hits = asset_neighbors.rank(seed, group, fragment=query.fragment, explain=True)
            skipped = 0
            if not seed["fragments"] and not any(row["decision"] == "采纳" for row in seed["assessments"]):
                reason = "这份素材还没有可比较的标注或本号采纳用途"
        # Refresh the original references and their lineage. Do not serve a stale label,
        # recent correction or a right inherited from an ancestor that has since changed.
        if (seed, group, cursor) != _batch(path, query) or selection() != scope:
            raise HTTPException(409, "素材、标注或当前账号已更新，请重新比较")
        by_id = {row["id"]: row for row in group}
        return dict(assetId=query.asset, viewer=query.viewer, generation=query.generation,
                    assetVersion=query.version, accessVersion=query.access, fragment=query.fragment,
                    method=query.method, mode=query.mode, usage=query.usage, sameVariant=query.same_variant,
                    compared=len(group)-skipped, skipped=skipped, next=cursor, reason=reason,
                    rows=[_result(query, seed, by_id[h["id"]], h) for h in hits])
    except (sqlite3.Error, ValueError, OSError, KeyError, TypeError):
        raise HTTPException(409, "素材记录暂不可核对，请刷新素材库后再试") from None
