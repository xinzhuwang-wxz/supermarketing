"""Persist only submitted reference lists. Existing per-item ledgers own all actual results."""

from datetime import datetime, timezone
from hashlib import sha256
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from . import asset_knowledge, asset_templates, sku_library
from .file_lock import FileLock
from .harnesses.store import read_json, write_json
from .output_lineage import folder


class FileItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=1000)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    commandId: UUID


class TemplateItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset: UUID
    version: int = Field(ge=1)
    accessVersion: str = Field(pattern=r"^[0-9a-f]{64}$")
    override: asset_templates.Shape | None
    commandId: UUID


class TemplateBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["templates"]
    batchId: UUID
    version: Literal[1]
    template: asset_templates.Shape
    rows: list[TemplateItem] = Field(min_length=1)


class FileBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["files"]
    batchId: UUID
    version: Literal[1]
    operation: Literal["script", "square", "page", "excerpt", "frame", "clip", "audio"]
    rows: list[FileItem] = Field(min_length=1)


def template_state(directory, request, owner, plan, *, starting=False):
    visible = {}
    with asset_knowledge.scope(directory, request) as (db, account, generation):
        if (account, generation) != (owner["accountId"], owner["bindingGeneration"]):
            raise HTTPException(409, "账号已切换，请重新打开批次")
        for row in plan["rows"]:
            key = row["asset"]
            try:
                asset = sku_library.allow(db, key, "research", account)
                if asset["version"] != row["version"] or asset_knowledge.access_version(db, asset) != row["accessVersion"]:
                    raise HTTPException(409, "原件或授权已变化，请重新选择")
                if not asset["mime"].startswith("image/"):
                    raise HTTPException(422, "仅支持图片")
                item = dict(row, override=row["override"] or "")
                if db.execute("SELECT 1 FROM asset_command WHERE id=?", (row["commandId"],)).fetchone():
                    cmd = asset_templates.Apply(
                        accountId=account, bindingGeneration=generation, batchId=plan["batchId"],
                        commandId=row["commandId"], template=plan["template"], override=row["override"],
                        assetVersion=row["version"], accessVersion=row["accessVersion"],
                    )
                    result = asset_knowledge.commit(db, asset, cmd, cmd, lambda: {})
                    child = sku_library.allow(db, result["id"], "research", account)
                    sku_library.verify_source_bytes(db, child)
                    item["result"] = result
                visible[key] = item
            except HTTPException:
                if starting:
                    raise
    return visible


def file_state(service, owner, plan):
    visible = []
    for row in plan["rows"]:
        try:
            detail = service.detail(row["path"])
            item = dict(row)
            receipt = next((r for r in detail["history"] if r["id"] == UUID(row["commandId"]).hex), None)
            if receipt:
                if (receipt.get("owner") != owner or receipt["input"].get("revision") != row["revision"]
                        or receipt["operation"] != plan["operation"] or receipt["input"]["path"] != row["path"]
                        or not receipt["input"]["current"] or not receipt["output"]["current"]):
                    raise HTTPException(409, "请核对原制作记录")
                item["receipt"] = receipt
            elif (folder(service.store.outputs) / (UUID(row["commandId"]).hex + ".json")).exists():
                # A receipt may have been filtered by current access checks.
                continue
            elif detail["revision"] != row["revision"]:
                item["error"] = "原件版本已变化，请核对后补件。"
            elif plan["operation"] not in {a["id"] for a in detail["actions"]}:
                item["error"] = "类型不符或超过 64 MiB，请按操作要求补件。"
            original = plan.get("originals", {}).get(row["commandId"])
            if original:
                try:
                    service.admit(original["path"])
                    item["original"] = original
                except HTTPException:
                    pass
            visible.append(item)
        except HTTPException:
            continue
    return visible


def register(router, store, service_type):
    def context(request, scope, kind):
        if any(header in request.headers for header in ("X-Editorial-Grant", "X-Flow-Grant")):
            raise HTTPException(403, "单次委托不包含批次读取权限")
        service = service_type(store, request=request)
        owner = service.library.selected()
        if not owner or scope != f"{owner['accountId']}_{owner['bindingGeneration']}":
            raise HTTPException(409, "账号或绑定代次变化，请重新选择")
        path = store.directory / "batch-plans" / kind / (sha256(scope.encode()).hexdigest() + ".json")
        return service, owner, path

    @router.get("/batches")
    def load(request: Request, response: Response, scope: str, kind: Literal["files", "templates"], batchId: UUID | None = None):
        response.headers["Cache-Control"] = "private, no-store"
        service, owner, path = context(request, scope, kind)
        records = read_json(path)
        history = [{"batchId": key, "at": item["at"], "count": len(item["rows"]), "version": item["version"]}
                   for key, item in reversed(records.items())]
        if not history:
            return {"history": history}
        entry = records.get(str(batchId) if batchId else history[0]["batchId"])
        if not entry or entry["version"] != 1:
            raise HTTPException(409, "未找到适用的批次或方法版本")
        rows = (template_state(store.accounts, request, owner, entry)
                if kind == "templates" else file_state(service, owner, entry))
        context(request, scope, kind)
        safe = {k: v for k, v in entry.items() if k not in ("rows", "originals")}
        return {"history": history, "batch": {**safe, "rows": rows, "hidden": len(entry["rows"]) - len(rows)}}

    @router.put("/batches")
    def start(request: Request, scope: str, plan: FileBatch | TemplateBatch):
        service, owner, path = context(request, scope, plan.kind)
        item = plan.model_dump(mode="json")
        key = item["batchId"]
        count = len(plan.rows)
        if (len({row.commandId for row in plan.rows}) != count or
                len({r.get("asset") or r.get("path") for r in item["rows"]}) != count):
            raise HTTPException(422, "同一件或操作编号不能重复")
        with FileLock(path.with_suffix(".lock")):
            records = read_json(path)
            if key in records:
                if any(records[key][k] != v for k, v in item.items()):
                    raise HTTPException(409, "原批次已固定，请重新查回")
                return {"batchId": key}
            if isinstance(plan, TemplateBatch):
                template_state(store.accounts, request, owner, item, starting=True)
            else:
                for row in plan.rows:
                    service.admit(row.path)
            context(request, scope, plan.kind)
            records[key] = dict(item, at=datetime.now(timezone.utc).isoformat())
            write_json(path, records)
        return {"batchId": key}

    @router.put("/batches/{batch_id}/{original}")
    def replace(request: Request, scope: str, batch_id: UUID, original: UUID, item: FileItem):
        service, _, path = context(request, scope, "files")
        with FileLock(path.with_suffix(".lock")):
            records = read_json(path)
            plan = records.get(str(batch_id))
            if not plan:
                raise HTTPException(404, "找不到本号原批次")
            replacement = item.model_dump(mode="json")
            if replacement in plan["rows"]:
                return {"commandId": item.commandId}
            previous = next((r for r in plan["rows"] if r["commandId"] == str(original)), None)
            if not previous or (folder(store.outputs) / (original.hex + ".json")).exists():
                raise HTTPException(409, "原操作已变化或已有回执，请重新查回")
            if any(row["commandId"] == str(item.commandId) or row["path"] == item.path
                   for row in plan["rows"] if row != previous):
                raise HTTPException(409, "清单已有此件")
            service.admit(previous["path"])
            service.admit(item.path)
            context(request, scope, "files")
            originals = plan.setdefault("originals", {})
            originals[str(item.commandId)] = originals.pop(str(original), previous)
            plan["rows"][plan["rows"].index(previous)] = replacement
            write_json(path, records)
        return {"commandId": item.commandId}
