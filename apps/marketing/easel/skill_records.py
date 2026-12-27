"""Account-bound handoffs for selected versions of content library files."""

from datetime import datetime, timezone
from hashlib import sha256
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .file_lock import FileLock
from .harnesses.store import read_json, write_json
from .output_revision import revision


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=1000)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class Handoff(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    commandId: UUID
    title: str = Field(min_length=1, max_length=160)
    skill: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    editor: str = Field(min_length=1, max_length=80)
    recipient: str = Field(min_length=1, max_length=80)
    goal: str = Field(min_length=1, max_length=2000)
    todo: str = Field(min_length=1, max_length=3000)
    files: list[Reference] = Field(min_length=1, max_length=32)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    commandId: UUID
    cardId: UUID
    base: int = Field(ge=1)
    action: Literal["adopt", "return"]
    editor: str = Field(min_length=1, max_length=80)
    note: str = Field(min_length=1, max_length=3000)


def register(router, store, service_type):
    def open_records(request, scope):
        if any(key in request.headers for key in ("X-Editorial-Grant", "X-Flow-Grant")):
            raise HTTPException(403, "单稿或流程委托不包含账号记录卡")
        service = service_type(store, request=request)
        owner = service.library.selected()
        if not owner or scope != f"{owner['accountId']}_{owner['bindingGeneration']}":
            raise HTTPException(409, "经营账号或绑定已变化，请切回原账号核对")
        directory = store.directory / "skill-records"
        return service, directory / (sha256(scope.encode()).hexdigest() + ".json")

    def check(service, files):
        for item in files:
            name = item["path"]
            source = service.admit(name)
            if revision(source, name) != item["revision"]:
                raise HTTPException(409, "原件已变化，请核对后另建记录卡")

    @router.get("/records")
    def records(request: Request, response: Response, scope: str):
        response.headers["Cache-Control"] = "private, no-store"
        service, path = open_records(request, scope)
        items = list(read_json(path).values())
        for card in items:
            try:
                check(service, card["files"])
            except (HTTPException, OSError):
                card["blocked"] = True
                card["files"] = []
        open_records(request, scope)
        return items[::-1]

    @router.get("/records/{identifier}/{index}")
    def download(request: Request, scope: str, identifier: UUID, index: int):
        service, path = open_records(request, scope)
        card = read_json(path).get(str(identifier))
        if not card or not 0 <= index < len(card["files"]):
            raise HTTPException(404, "未找到本号交接件")
        item = card["files"][index]
        source = service.admit(item["path"])
        with source.open("rb") as stream:
            content = stream.read(64 * 1024 * 1024 + 1)
        if len(content) > 64 * 1024 * 1024:
            raise HTTPException(413, "请在内容库核对大文件")
        check(service, [item])
        open_records(request, scope)
        return Response(content, media_type="application/octet-stream", headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(source.name),
            "Cache-Control": "private, no-store",
        })

    @router.post("/records")
    def save(request: Request, scope: str, change: Handoff | Decision):
        service, path = open_records(request, scope)
        data = change.model_dump(mode="json")
        command = data["commandId"]
        with FileLock(path.with_suffix(".lock")):
            items = read_json(path)
            for existing in items.values():
                for event in [existing, *existing["decisions"]]:
                    if event["commandId"] == command:
                        if any(event.get(key) != value for key, value in data.items()):
                            raise HTTPException(409, "编号已用于另一项操作，请先查回")
                        return {"cardId": existing["commandId"], "commandId": command}
            data["at"] = datetime.now(timezone.utc).isoformat()
            if isinstance(change, Handoff):
                if len({f.path for f in change.files}) != len(change.files):
                    raise HTTPException(422, "同一原件只能添加一次")
                card = items[command] = dict(data, decisions=[])
            else:
                card = items.get(data["cardId"])
                if not card:
                    raise HTTPException(404, "当前账号没有这张记录卡")
                if change.base != 1 + len(card["decisions"]):
                    raise HTTPException(409, "已有新决定，请重读记录卡")
                if change.editor != card["recipient"]:
                    raise HTTPException(409, "请由指定的接手编辑登记")
                card["decisions"].append(data)
            check(service, card["files"])
            open_records(request, scope)
            write_json(path, items)
        return {"cardId": card["commandId"], "commandId": command}
