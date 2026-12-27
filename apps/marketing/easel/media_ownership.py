"""Private prompt grants for the media runner. Shell arguments and output files never assign an owner."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
import unicodedata
from pathlib import Path

from fastapi import HTTPException

from .dispatch_authority import readonly, has_table
from .operating_accounts_api import selected_account, cookie
from .operating_accounts import AccountDirectory

LAUNCH_KEY = "DSH_MARKETING_MEDIA_KEY"
_LAUNCH_SECRET = os.environ.pop(LAUNCH_KEY, None)
SHELL_TICKET = "DSH_MARKETING_MEDIA_TICKET"


def _account(accounts, key, generation, *, check_access=True):
    current = accounts.get(key)
    if type(generation) is not int or current["bindingGeneration"] != generation:
        raise HTTPException(409, "经营账号绑定已变化，请核对原任务")
    if (
        check_access
        and current["bound"]
        and "identity" not in accounts.binding_status(key, generation)["actions"]
    ):
        raise HTTPException(403, "账号授权不可用，请核对绑定")
    return {"accountId": key, "bindingGeneration": generation, "platform": current["platform"]}


def _ticket(secret, native, request):
    payload = json.dumps([native, request], ensure_ascii=False, separators=(",", ":"))
    return hmac.digest(secret.encode(), payload.encode(), "sha256").hex()


def bind_native_prompt(accounts, native, request, scope, turn, session):
    """Admit the RPC identity before dispatch. Standalone gateways cannot mint grants."""
    secret = _LAUNCH_SECRET
    if not secret:
        return
    if (
        not all(isinstance(v, str) and v for v in (native, request, turn, session))
        or "accountId" not in scope
    ):
        raise HTTPException(409, "原生会话或创作账号范围不完整")
    owner = (
        _account(accounts, scope["accountId"], scope.get("bindingGeneration"), check_access=False)
        if scope["accountId"]
        else {}
    )
    ticket = _ticket(secret, native, request)
    signature = hashlib.sha256(ticket.encode()).hexdigest()
    encoded = json.dumps(owner, sort_keys=True)
    with accounts.db() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS media_prompt (
            signature TEXT PRIMARY KEY, native TEXT NOT NULL, rpc TEXT NOT NULL, turn TEXT NOT NULL,
            session TEXT NOT NULL, owner TEXT NOT NULL)""")
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM media_prompt WHERE native=? AND rpc=?", (native, request)
        ).fetchone()
        if row and tuple(row)[1:] != (native, request, turn, session, encoded):
            raise HTTPException(409, "原生媒体请求已绑定其他创作范围")
        if row:
            db.execute(
                "UPDATE media_prompt SET signature=? WHERE native=? AND rpc=?", (signature, native, request)
            )
        else:
            db.execute(
                "INSERT INTO media_prompt VALUES(?,?,?,?,?,?)",
                (signature, native, request, turn, session, encoded),
            )


def require_owner(accounts, owner, account_id):
    """A missing pre-migration scope is not evidence of a selected owner."""
    if owner == {}:
        return
    if owner is None:
        with readonly(accounts.root / "accounts.sqlite3") as db:
            if not has_table(db, "account") or not db.execute("SELECT 1 FROM account LIMIT 1").fetchone():
                return
    if not isinstance(owner, dict) or not account_id or owner.get("accountId") != account_id:
        raise HTTPException(403, "请核对媒体任务的原创作账号")
    current = _account(accounts, account_id, owner.get("bindingGeneration"))
    if current != owner:
        raise HTTPException(409, "原媒体任务的平台或绑定已变化")


def viewer(accounts, request):
    if not request or not request.cookies.get(cookie):
        return None
    account = selected_account(accounts, request)
    if not account:
        raise HTTPException(403, "账号选择已过期，请重新选择")
    return account


def issuer(accounts, *, check=True):
    token = os.environ.get(SHELL_TICKET)
    native = os.environ.get("DSH_SESSION_ID")
    if not native and not token:
        if os.environ.get("EASEL_AGENT_RUNTIME") == "dsh" or os.environ.get("DSH_SHELL"):
            raise ValueError("原生媒体任务缺少可核验的发起会话，请回到原对话")
        return {}
    if not native or not token or not re.fullmatch(r"[a-f0-9]{64}", token):
        raise ValueError("缺少可核验的媒体任务授权，请从工作台的原对话发起")
    signature = hashlib.sha256(token.encode()).hexdigest()
    with readonly(accounts.root / "accounts.sqlite3") as db:
        row = (
            has_table(db, "media_prompt")
            and db.execute(
                "SELECT owner FROM media_prompt WHERE signature=? AND native=?", (signature, native)
            ).fetchone()
        )
    if not row:
        raise ValueError("无法核实原生媒体请求，请回到原对话")
    owner = json.loads(row["owner"])
    if check:
        try:
            require_owner(accounts, owner, owner.get("accountId"))
        except HTTPException as exc:
            raise ValueError(exc.detail) from None
    return owner


def path_key(relative):
    return unicodedata.normalize("NFC", relative).casefold()


def _output_index(accounts):
    from .media_tasks import _submission_record

    directory = accounts.root / "media-tasks"
    index = {}
    if directory.is_symlink() or (directory / "submissions").is_symlink():
        raise HTTPException(503, "媒体归属目录异常")
    for folder in (directory, directory / "submissions"):
        for path in folder.glob("*.json"):
            try:
                if path.is_symlink():
                    raise ValueError
                row = json.loads(path.read_bytes()) if folder == directory else _submission_record(path)
                owner = row.get("owner")
                if folder == directory:
                    files = {name: None for name in row.get("files", [])}
                    files.update({a["path"]: a["digest"] for a in row.get("artifacts", [])})
                else:
                    files = dict(row.get("files", {}))
                if not files and row.get("output"):
                    files[row["output"]] = None
                for name, digest in files.items():
                    index.setdefault(path_key(name), []).append((owner, digest))
            except (ValueError, OSError, AttributeError, TypeError, KeyError):
                # Unreadable receipts are counted by the task inventory. Never infer a new owner.
                continue
    return index


def guard_destination(accounts, target, owner):
    """Serialize this check with the pre-submit receipt for the same output."""
    key = path_key(target)
    try:
        for existing, _ in _output_index(accounts).get(key, []):
            require_owner(accounts, existing, owner.get("accountId"))
            if (existing or {}) != owner:
                raise ValueError("该媒体位置已有其他归属，请另存新文件")
        with readonly(accounts.root / "accounts.sqlite3") as db:
            if has_table(db, "output_grant"):
                for row in db.execute(
                    "SELECT owner FROM output_grant WHERE path IN (?,?)", (key, key.partition("/")[0] + "/")
                ):
                    if json.loads(row[0]) != owner:
                        raise ValueError("该内容库位置已有其他归属，请另存新文件")
    except (HTTPException, sqlite3.Error, OSError):
        raise ValueError("该媒体位置的归属无法核验，请使用原账号或另存新文件") from None


def require_output_owner(web, request, relative, *, verify_bytes=True, author=None):
    accounts = web.OPERATING_ACCOUNTS
    state = getattr(request, "state", None)
    index = getattr(state, "media_task_owners", None)
    if index is None:
        index = _output_index(accounts)
        if state is not None:
            state.media_task_owners = index
    matches = index.get(path_key(relative), [])
    if not matches:
        return None
    account = author["accountId"] if author is not None else viewer(accounts, request)
    result = None
    digest = None
    for owner, expected in matches:
        require_owner(accounts, owner, account)
        if owner:
            result = owner["accountId"]
            if author is not None and any(author.get(k) != owner[k] for k in owner):
                raise HTTPException(403, "媒体任务与当前托管范围不一致")
            if verify_bytes and expected:
                if digest is None:
                    with (web.OUTPUTS_DIR / relative).open("rb") as stream:
                        digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest != expected:
                    raise HTTPException(409, "媒体任务原件已变化，请核对原记录")
    return result


def record_owner(accounts, record, account):
    if "owner" not in record and any(
        k in record for k in ("accountId", "generationAccount", "bindingGeneration")
    ):
        raise HTTPException(403, "历史媒体任务归属待核实")
    require_owner(accounts, record.get("owner"), account)


def require_issuer(accounts, record, *, resume_key=None):
    owner = record.get("owner")
    try:
        if resume_key and (ticket := os.environ.get("SUPERMARKETING_RESUME_AUTH")):
            signature = hashlib.sha256(ticket.encode()).hexdigest()
            path = accounts.root / "media-tasks" / (resume_key + "-" + signature + ".resume")
            if path.is_symlink() or path.read_text() != resume_key:
                raise ValueError("原媒体续取授权不可用")
            record_owner(accounts, record, owner and owner.get("accountId"))
            return
        current = issuer(accounts)
        record_owner(accounts, record, current.get("accountId"))
        if (owner or {}) != current:
            raise ValueError("当前账号与原媒体任务不一致")
    except HTTPException as exc:
        raise ValueError(exc.detail) from None


def accounts_for(project, operations):
    accounts = AccountDirectory(project)
    accounts.root = Path(operations)
    return accounts
