"""Strict command contracts and private, revocable single-variant grants."""

from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
import re
import secrets
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from easel.file_lock import FileLock
from easel.harnesses.store import write_json
from easel.manuscripts import Conflict
from easel.manuscript_drafts import ImageEvidence, VisualReview
from easel.runtime_control import runtime_directory

RequestId = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_:-][a-zA-Z0-9_.:-]*$")]
Revision = Annotated[int, Field(ge=1)]
Title = Annotated[str, Field(max_length=1000)]
Body = Annotated[str, Field(max_length=100000)]
DENIED = "协作授权不存在或已停用"


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Read(Command):
    requestId: RequestId | None = None


class Operation(Command):
    baseRevision: Revision
    requestId: RequestId


class Change(Operation):
    rationale: str = Field(default="", max_length=4000)


class Copy(Change):
    title: Title | None = None
    body: Body | None = None


class Source(Change):
    source: str = Field(min_length=1, max_length=4096, pattern=r"^https?://[^\s]+$")


class Edit(Copy):
    # These fields are intentionally absent from the Agent's Copy schema.
    summary: str | None = Field(default=None, max_length=2000)
    media: list[str] | None = Field(default=None, max_length=32)
    placements: dict[str, int] | None = Field(default=None, max_length=32)
    captions: dict[str, Annotated[str, Field(max_length=4096)]] | None = Field(default=None, max_length=32)
    coverMissing: bool | None = None
    imageEvidence: dict[str, ImageEvidence] | None = Field(default=None, max_length=32)
    visualReview: VisualReview | None = None
    action: Literal["edit"]


class Lock(Change):
    action: Literal["lock"]
    locked: bool


class Undo(Change):
    action: Literal["undo"]
    targetRevision: Revision


class Resolve(Copy):
    sourceChecked: bool = False
    summary: str | None = Field(default=None, max_length=2000)
    mediaChoice: Literal["base", "current", "incoming", "proposed"] | None = None
    placements: dict[str, int] | None = Field(default=None, max_length=32)
    action: Literal["resolve"]
    conflictId: RequestId
    decision: Literal["current", "incoming", "manual"]


class Grant(Operation):
    enabled: bool


AGENT_TOOLS = {
    "editorial_read": (Read, "查看获授权的原稿和平台正文。可按 requestId 查回操作回执。"),
    "editorial_source": (Source, "在共同版本的首段后补出处链接。冲突须交由人处理，重试沿用原参数和 requestId。"),
    "editorial_edit": (Copy, "按 baseRevision 提交标题或正文修改。修改后须人工复审，不可排期、交付或发布。"),
}


def grant_file():
    directory = runtime_directory() / "editorial"
    path = directory / "grants.json"
    if directory.is_symlink() or path.is_symlink():
        raise OSError("授权存储路径无效")
    return path


def read_grants():
    path = grant_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except FileNotFoundError:
        return {}
    except ValueError as error:
        raise OSError("授权记录损坏") from error


@contextmanager
def grant_transaction():
    path = grant_file()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with FileLock(path.with_suffix(".lock")):
        data = read_grants()
        yield data
        write_json(path, data)


def grant_for(grants: dict, grant_id: str):
    if re.fullmatch(r"[a-f0-9]{32}", grant_id):
        for record in grants.values():
            if record.get("grantId") == grant_id:
                return record
    raise ValueError(DENIED)


def _subject(scope):
    # Browser sessions own live grants. The business subject owns their receipts.
    fields = ("manuscriptId", "variantId", "accountId", "platform", "generation", "ownerEpoch", "createdAt")
    if not scope or any(key not in scope for key in fields):
        return None
    return sha256(json.dumps([scope[key] for key in fields], separators=(",", ":")).encode()).hexdigest()


def grant_history(record, scope):
    """A viewer may inspect receipts only for this exact owner and binding generation."""
    subject = _subject(scope)
    if not subject:
        return {}
    original = _subject(record.get("scope"))
    history = {}
    for key, row in record.get("operations", {}).items():
        owner = row.get("subject")
        if owner is None and row.get("grantId") and row["grantId"] == record.get("grantId"):
            owner = original
        if owner == subject:
            history[key] = {field: row[field] for field in ("enabled", "baseRevision", "grantId")}
    return history


def change_grant(record: dict, cmd: Grant, scope: dict, revision: int) -> None:
    """A replay may acknowledge a revoked grant, but must never re-enable it."""
    operations = record.setdefault("operations", {})
    prior = operations.get(cmd.requestId)
    if prior is not None:
        if (prior["enabled"], prior["baseRevision"]) != (cmd.enabled, cmd.baseRevision):
            raise Conflict("授权操作编号已被占用")
        return
    if cmd.baseRevision != revision:
        raise Conflict("稿件版本已变化，请刷新后确认授权")
    previous = _subject(record.get("scope"))
    if previous and record.get("grantId"):
        for row in operations.values():
            if row.get("grantId") == record["grantId"]:
                row.setdefault("subject", previous)
    owner = _subject(scope) if cmd.enabled else previous
    if cmd.enabled:
        if not record.get("grantId") or record.get("scope") != scope:
            record.update(grantId=secrets.token_hex(16), token=secrets.token_hex(32), scope=scope)
    else:
        record.clear()
        record.update(grantId="", operations=operations)
    operations[cmd.requestId] = dict(enabled=cmd.enabled, baseRevision=revision,
                                     grantId=record["grantId"], subject=owner)
