"""Durable admission and receipts for one-shot manuscript illustrations."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from typing import Literal

from fastapi import HTTPException
from PIL import Image

from .media_tasks import content_signature
from .operating_accounts import AccountDirectory
from .recovery_fence import require_dispatch


def digest(value) -> str:
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def art_error(code: int, message: str, state="outcome_unknown"):
    return HTTPException(code, message, headers={"X-Art-State": state})


CoverPlatform = Literal["wechat-oa", "xiaohongshu", "douyin", "kuaishou"]
COVER_FRAMES: dict[CoverPlatform, tuple[int, int]] = {
    "wechat-oa": (1880, 800),
    "xiaohongshu": (1080, 1440),
    "douyin": (1080, 1440),
    "kuaishou": (1080, 1440),
}


def _verify(outputs: Path, relative: str, scope: dict) -> str:
    if not isinstance(relative, str) or not re.fullmatch(
        r"editorial-[a-f0-9]{32}/cover\.png", relative
    ):
        raise ValueError
    file = outputs / relative
    if file.is_symlink() or file.parent.is_symlink() or not file.is_file():
        raise ValueError
    if scope["method"] in {"ark-seedream", "deepseek-svg"}:
        try:
            with file.open("rb") as stream:
                with Image.open(stream, formats=["PNG"]) as image:
                    if image.size != COVER_FRAMES.get(scope["platform"]) or image.is_animated:
                        raise ValueError
                    image.load()
                stream.seek(0)
                return sha256(stream.read()).hexdigest()
        except (Image.DecompressionBombError, SyntaxError):
            raise ValueError from None
    return content_signature(file)


@dataclass
class ArtOperation:
    accounts: AccountDirectory
    outputs: Path
    scope: dict
    payload_hash: str | None
    operation_id: str
    legacy: bool
    dispatched: bool = False
    audit: dict | None = None
    reserved_folder: str | None = None

    def _read(self, *, claim=False):
        with self.accounts.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS manuscript_art (
                operation_id TEXT PRIMARY KEY, scope TEXT NOT NULL, payload_hash TEXT NOT NULL,
                state TEXT NOT NULL, media TEXT, signature TEXT,
                started INTEGER NOT NULL DEFAULT (unixepoch()), finished INTEGER
            )""")
            # Reserve before the provider call. A process death leaves the request frozen.
            if claim:
                db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM manuscript_art WHERE operation_id=?",
                (self.operation_id,),
            ).fetchone()
            scope = json.dumps({**self.scope, **(self.audit or {})}, sort_keys=True)
            if row:
                saved = json.loads(row["scope"])
                generation = saved.pop("bindingGeneration", None)
                saved.pop("packageVersion", None)
                saved.pop("contractDigest", None)
                if (
                    saved != self.scope
                    or self.payload_hash is not None
                    and row["payload_hash"] != self.payload_hash
                ):
                    raise art_error(
                        409, "该出图编号已用于其他稿件、版本或构图要求", "conflict"
                    )
                if generation is not None and generation != self.accounts._row(db, saved["accountId"])["generation"]:
                    raise art_error(409, "出图账号绑定已变化，请核对原记录", "conflict")
                if row["state"] == "rejected":
                    raise art_error(
                        409,
                        "供应方已明确拒绝原出图请求，请核对配置后重新发起",
                        "rejected",
                    )
                if row["state"] != "succeeded" or claim:
                    raise art_error(
                        409, "出图已提交，请查回原请求或核实计费，未重复出图"
                    )
                if self.legacy:
                    raise art_error(
                        409,
                        "相同内容已有出图记录，请核对内容库，使用稿件和版本编号确认归属",
                        "conflict",
                    )
                return row
            if claim:
                if db.execute(
                    """SELECT 1 FROM manuscript_art
                        WHERE payload_hash=? AND state='outcome_unknown'""",
                    (self.payload_hash,),
                ).fetchone():
                    raise art_error(409, "相同出图要求已有待核实请求，请先查回原编号")
                db.execute(
                    """INSERT INTO manuscript_art(operation_id,scope,payload_hash,state,media)
                    VALUES(?,?,?,'outcome_unknown',?)""",
                    (self.operation_id, scope, self.payload_hash,
                     self.reserved_folder + "/cover.png" if self.reserved_folder else None),
                )
        return None

    def recover(self, lookup_only: bool) -> dict | None:
        try:
            row = self._read()
            if row is None:
                if lookup_only:
                    raise art_error(404, "未找到该编号的出图请求", "not_submitted")
                return None
            if _verify(self.outputs, row["media"], self.scope) != row["signature"]:
                raise ValueError
            return {"media": [row["media"]], "method": self.scope["method"]}
        except (ValueError, OSError, sqlite3.Error):
            raise art_error(
                409, "出图记录或原图无法核验，请检查内容库，未重复出图"
            ) from None

    def dispatch(self):
        require_dispatch(self.accounts.root)
        try:
            self._read(claim=True)
        except (OSError, sqlite3.Error):
            raise art_error(503, "出图请求无法登记，已暂停提交") from None
        self.dispatched = True

    def finish(self, result: dict | None):
        try:
            relative = signature = None
            if result is not None:
                if result["method"] != self.scope["method"]:
                    raise ValueError
                (relative,) = result["media"]
                if self.reserved_folder and relative != self.reserved_folder + "/cover.png":
                    raise ValueError
                signature = _verify(self.outputs, relative, self.scope)
            with self.accounts.db() as db:
                saved = db.execute(
                    """UPDATE manuscript_art SET state=?, media=?, signature=?, finished=unixepoch()
                    WHERE operation_id=? AND state='outcome_unknown' AND payload_hash=? AND scope=?""",
                    (
                        "succeeded" if result is not None else "rejected",
                        relative,
                        signature,
                        self.operation_id,
                        self.payload_hash,
                        json.dumps({**self.scope, **(self.audit or {})}, sort_keys=True),
                    ),
                )
                if saved.rowcount != 1:
                    raise ValueError
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            raise art_error(
                503, "出图结果暂时无法核验，请查回原请求，勿重复付费"
            ) from None
