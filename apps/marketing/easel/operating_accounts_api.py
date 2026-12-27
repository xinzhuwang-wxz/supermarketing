"""Account-scoped commands for the existing local operator workbench."""

from hashlib import sha256
from secrets import token_urlsafe
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from .operating_accounts import AccountDirectory
from .account_directory_page import page
from .account_activity import recent_work
from .read_ledger import ledger
from .account_packages import AccountPackages
from . import account_packages_api, account_auth, legacy_import_api
from starlette.concurrency import run_in_threadpool


class AccountCommand(BaseModel):
    commandId: UUID
    action: Literal["create", "edit", "bind", "unbind", "identity", "save-note"]
    accountId: UUID | None = None
    platform: str = ""
    displayName: str = Field(default="", max_length=120)
    generation: int = Field(default=0, ge=0)
    revision: int = Field(default=0, ge=0)
    grantId: str = Field(default="", max_length=180)
    note: str = Field(default="", max_length=4000)


class SelectionGuard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: UUID | None
    generation: int | None = Field(strict=True, ge=0)

    @model_validator(mode="after")
    def check_source(self):
        if (self.active is None) != (self.generation is None):
            raise ValueError("当前账号与绑定代次必须同时提供或同时为空")
        return self


class TargetGuard(SelectionGuard):
    targetGeneration: int = Field(strict=True, ge=0)
    targetRevision: int = Field(strict=True, ge=0)


def legacy_selection_body(value):
    # Some clients serialize a bodyless command as {}. Never discard a supplied field.
    return None if value == {} else value


ClearBody = Annotated[SelectionGuard | None, BeforeValidator(legacy_selection_body)]
SelectBody = Annotated[TargetGuard | None, BeforeValidator(legacy_selection_body)]


cookie = "sm_account_context"

def sessions(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS account_session (handle TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES account(id))"
    )

def token_digest(request):
    return sha256(request.cookies.get(cookie, "").encode()).hexdigest()

def begin_selection(db, request, expected):
    # Recheck the source and target under the same write lock as the session
    # change. Older integrations may still send a bodyless select request.
    db.execute("BEGIN IMMEDIATE")
    sessions(db)
    if expected is None:
        return
    source = db.execute("""SELECT s.account_id, a.generation FROM account_session s
                           JOIN account a ON a.id=s.account_id WHERE s.handle=?""",
                        (token_digest(request),)).fetchone()
    actual = tuple(source) if source else (None, None)
    if actual != (str(expected.active) if expected.active else None, expected.generation):
        raise HTTPException(409, "当前账号或绑定已变化，请刷新后重新选择")


def selected_scope(root, request):
    """Resolve one local session and its current binding in a single read transaction."""
    if not request.cookies.get(cookie):
        return None
    with ledger(root / "accounts.sqlite3", "account_session") as db:
        if db is None:
            return None
        row = db.execute("""SELECT s.account_id, a.generation FROM account_session s
                            LEFT JOIN account a ON a.id=s.account_id WHERE s.handle=?""",
                         (token_digest(request),)).fetchone()
        if row and (type(row[1]) is not int or row[1] < 0):
            raise HTTPException(409, "当前账号归属不完整，请重新选择经营账号")
        return tuple(row) if row else None


def selected_account(directory, request):
    selection = selected_scope(directory.root, request)
    return selection[0] if selection else None


def routes(directory: AccountDirectory, platforms, auth_handlers=(), stop_auth=None, *, collect_live=None, check_live=None, on_bind=None):
    router = APIRouter(prefix="/api/operating-accounts")
    def active(request):
        return selected_account(directory, request)

    @router.get("")
    def listing(
        request: Request, response: Response, overview: bool = False,
        limit: int | None = Query(None, ge=0, le=100), offset: int = Query(0, ge=0, le=2**53-1),
        query: str = Query("", max_length=240), platform: str = "", brand: str = "", group: str = "",
        exactName: str = Query("", max_length=120),
        binding: str = Query("", pattern="^(bound|unbound|)$"),
    ):
        scope = selected_scope(directory.root, request)
        viewer = scope[0] if scope else None
        labels = {key: value["name"] for key, value in platforms().items()}
        if limit is not None or offset or query or platform or brand or group or binding or exactName:
            result = page(directory, viewer, labels, overview=overview, limit=25 if limit is None else limit,
                          offset=offset, query=query, platform=platform, brand=brand, group=group, binding=binding, exact_name=exactName)
        else:
            # Existing integrations still consume the complete, unfiltered list.
            accounts = directory.list_accounts(overview=True, viewer=viewer) if overview else directory.list_accounts()
            for item in accounts:
                if item["accountId"] != viewer:
                    item["subject"] = None
            result = {"accounts": accounts}
        if selected_scope(directory.root, request) != scope:
            raise HTTPException(409, "账号或绑定版本已更改，请刷新账号目录")
        response.headers["Cache-Control"] = "private, no-store"
        return {**result, "active": viewer,
                "platforms": [{"platform": key, "name": name} for key, name in labels.items()]}

    @router.get("/grants/{platform}")
    def grants(platform: str):
        return {"grants": directory.options(platform)}

    @router.post("/clear-selection")
    def clear(request: Request, response: Response, expected: ClearBody = None):
        with directory.db() as db:
            begin_selection(db, request, expected)
            db.execute("DELETE FROM account_session WHERE handle=?", (token_digest(request),))
        response.delete_cookie(cookie, path="/api/operating-accounts")
        response.delete_cookie(cookie, path="/api")
        return {"active": None}

    @router.post("/{account_id}/select")
    def select(account_id: UUID, request: Request, response: Response, expected: SelectBody = None):
        account_id = str(account_id)
        handle = token_urlsafe(32)
        with directory.db() as db:
            begin_selection(db, request, expected)
            target = db.execute("SELECT generation, revision FROM account WHERE id=?", (account_id,)).fetchone()
            if target is None:
                raise HTTPException(404, "经营账号不存在")
            if expected and tuple(target) != (expected.targetGeneration, expected.targetRevision):
                raise HTTPException(409, "目标账号或绑定已变化，请刷新后重新选择")
            db.execute(
                "DELETE FROM account_session WHERE handle=?", (token_digest(request),)
            )
            db.execute(
                "INSERT INTO account_session VALUES(?,?)",
                (sha256(handle.encode()).hexdigest(), account_id),
            )
        response.delete_cookie(cookie, path="/api/operating-accounts")
        response.set_cookie(
            cookie,
            handle,
            httponly=True,
            samesite="strict",
            path="/api",
        )
        return {"accountId": account_id}

    @router.get("/{account_id}/private-note")
    def note(account_id: UUID, request: Request):
        return directory.read_note(str(account_id), active(request))

    @router.get("/{account_id}/recent-work")
    def activity(account_id: UUID, request: Request, response: Response,
                 generation: int = Query(ge=0), work: UUID | None = None):
        account = str(account_id)
        scope = selected_scope(directory.root, request)
        if not scope or scope[0] != account:
            raise HTTPException(403, "请先选择当前经营账号")
        if scope[1] != generation:
            raise HTTPException(409, "绑定已变化，请刷新账号")
        items = recent_work(directory.root, account, str(work) if work else None)
        if selected_scope(directory.root, request) != scope:
            raise HTTPException(409, "账号或绑定已变化，请刷新账号")
        response.headers["Cache-Control"] = "private, no-store"
        return {"accountId": account, "generation": generation, "items": items}

    @router.get("/{account_id}/check-action")
    def check_action(account_id: UUID, request: Request, response: Response,
                     action: Literal["collect", "draft_create", "browser_draft", "publish"],
                     generation: int = Query(ge=0)):
        """Resolve local authorization with the same guard as execution. Never invoke a provider."""
        account = str(account_id)
        if active(request) != account:
            raise HTTPException(403, "请先选择当前经营账号")
        if action == "draft_create" and directory.get(account)["platform"] == "wechat-oa":
            context, _ = directory.wechat_draft_preparation_scope(account, generation, action=action)
        else:
            context = directory.resolve(account, generation, action)
        if selected_scope(directory.root, request) != (account, generation):
            raise HTTPException(409, "账号或绑定已变化，请刷新账号")
        response.headers["Cache-Control"] = "private, no-store"
        return {"accountId": account, "generation": generation, "action": action, "mode": context.mode}

    @router.get("/{account_id}/binding-status")
    def binding_status(account_id: UUID, request: Request, generation: int = Query(ge=0), explain: bool = False):
        account = str(account_id)
        if active(request) != account:
            raise HTTPException(403, "请先选择当前经营账号")
        return directory.binding_status(account, generation, explain=explain, external=True)

    @router.post("/commands")
    async def command(body: AccountCommand, request: Request):
        data = body.model_dump(mode="json", exclude={"commandId"})
        if body.action != "create" and active(request) != data["accountId"]:
            raise HTTPException(403, "请先在当前经营账号中执行此操作")
        if body.action == "unbind" and stop_auth is not None:
            async with account_auth.command_lock(body.accountId, body.generation):
                result = await run_in_threadpool(directory.command, str(body.commandId), data, platforms())
                await stop_auth(str(body.accountId), body.generation)
                return result
        result = await run_in_threadpool(directory.command, str(body.commandId), data, platforms())
        if body.action == "bind" and on_bind is not None:
            return await on_bind(result, request)
        return result

    if auth_handlers:
        router.include_router(account_auth.routes(directory, active, auth_handlers))
    from . import method_canvas
    router.include_router(method_canvas.routes(directory, active))
    router.include_router(method_canvas.compilation_catalog(directory, active))
    from . import scoped_analytics
    router.include_router(scoped_analytics.routes(directory, active, collect_live, check_live=check_live))
    router.include_router(account_packages_api.routes(AccountPackages(directory), active))
    router.include_router(legacy_import_api.routes(directory, active))
    from . import node_context
    router.include_router(node_context.routes(directory, active))
    return router
