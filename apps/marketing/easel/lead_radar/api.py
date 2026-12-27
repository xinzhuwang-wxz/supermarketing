from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StrictBool

from .matching import Rules, ModelUnavailable, check_model
from .public import PublicSource
from .source import SnapshotUnavailable, post_identity, monitored_link


class Account(BaseModel):
    url: str = Field(max_length=2000)
    label: str = Field(default="", max_length=80)
    confirmedUrl: str = Field(default="", max_length=2000)
    kind: Literal["author", "work"] = "author"


class Enabled(BaseModel):
    enabled: StrictBool


def _consent(request):
    return request.headers.get("X-Radar-Scope", ""), request.headers.get("X-Radar-Paid", "")


def routes(instance, *, directory=None, check_live=None):
    from .ownership import RadarScopes
    scopes = RadarScopes(instance, directory, check_live) if directory else None
    router = APIRouter(prefix="/api/lead-radar")

    async def resolve(request: Request):
        return scopes.request(request) if scopes else instance

    @router.get("")
    async def overview(radar=Depends(resolve)):
        return radar.overview()

    @router.get("/settings")
    async def read_rules(radar=Depends(resolve)):
        return radar.rules()

    @router.get("/sources")
    async def source_availability(radar=Depends(resolve)):
        return radar.source_availability()

    def login_sessions(radar):
        login = getattr(radar.source, "login", None)
        if login is None:
            raise HTTPException(503, "当前实例未装载网页登录来源")
        return login

    @router.get("/login")
    async def login_status(radar=Depends(resolve)):
        login = login_sessions(radar)
        return {
            platform: ("managed" if scopes and scopes.route(radar, platform)["role"] != "legacy"
                       else login.status(platform))
            for platform in ("xiaohongshu", "douyin")
        }

    @router.post("/login/{platform}/{action}")
    async def login_action(
        platform: Literal["xiaohongshu", "douyin"],
        action: Literal["open", "save", "clear"],
        radar=Depends(resolve),
    ):
        radar.writable()
        if scopes and scopes.route(radar, platform)["role"] != "legacy":
            raise HTTPException(409, "本号登录由采集账号池管理，请在账号页核对授权")
        login = login_sessions(radar)
        try:
            if action == "open":
                login.start(platform)
            elif action == "save":
                await login.save(platform)
            else:
                await login.clear(platform)
        except SnapshotUnavailable as error:
            raise HTTPException(409, str(error)) from error
        return {"status": login.status(platform)}

    @router.post("/public-diagnostic")
    async def public_diagnostic(post: Account, radar=Depends(resolve)):
        try:
            target = post_identity(post.url)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        radar.writable()
        async with radar.lock:
            try:
                return await PublicSource().diagnose(*target)
            except SnapshotUnavailable as error:
                return {"status": error.status, "detail": str(error)}

    def store_rules(radar, request, *, replacement=None, enabled=None):
        radar.writable()
        with radar.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = radar.read_rules(db)
            scope = radar.billing_scope(db, current)
            if replacement is not None:
                rules = replacement
                action = "settings"
            else:
                if enabled and not current.configured():
                    raise HTTPException(409, "请先设置想找的评论")
                rules = current.model_copy(update={"automatic": enabled})
                action = "automatic"
            if rules.automatic:
                radar.authorize(scope, _consent(request), action,
                                paid=rules.source_mode == "justoneapi" and scope["enabled_authors"] > 0)
            if replacement is not None and rules.source_mode in ("auto", "login", "public"):
                if _consent(request)[0]:
                    radar.authorize(scope, _consent(request), action, paid=False)
                    radar.pin(db, scope)
            db.execute("INSERT OR REPLACE INTO settings VALUES(1,?)", (rules.model_dump_json(),))
        radar.cleanup(rules)
        return rules

    @router.put("/settings")
    async def save_rules(rules: Rules, request: Request, radar=Depends(resolve)):
        return store_rules(radar, request, replacement=rules)

    @router.patch("/automatic")
    async def set_automatic(req: Enabled, request: Request, radar=Depends(resolve)):
        return store_rules(radar, request, enabled=req.enabled)

    @router.post("/model-test")
    async def model_test(rules: Rules, radar=Depends(resolve)):
        if not rules.model:
            raise HTTPException(422, "请输入已安装的本机模型名称")
        try:
            await check_model(rules)
        except ModelUnavailable as e:
            raise HTTPException(503, str(e)) from e
        return {"ok": True}

    @router.post("/accounts")
    async def add(account: Account, request: Request, radar=Depends(resolve)):
        radar.writable()
        try:
            if account.kind == "work":
                platform, link, post = post_identity(account.url)
                if platform != "douyin":
                    raise ValueError("单篇监控目前支持抖音作品")
                identity = platform, "work:" + post
            else:
                identity, link = monitored_link(account.url)
        except ValueError as e:
            raise HTTPException(
                422,
                "请粘贴抖音视频或图文作品的完整链接"
                if account.kind == "work"
                else str(e),
            ) from e
        with radar.db() as db:
            db.execute("BEGIN IMMEDIATE")
            rules = radar.read_rules(db)
            if account.kind == "author":
                if rules.automatic and rules.source_mode == "justoneapi" and account.confirmedUrl != account.url:
                    raise HTTPException(409, "请核对新增作者和自动检查费用")
                scope = radar.billing_scope(db, rules)
                radar.authorize(scope, _consent(request), "add",
                                paid=rules.automatic and rules.source_mode == "justoneapi")
                if _consent(request)[0] and rules.source_mode in ("auto", "login", "public"):
                    radar.pin(db, scope, platform=identity[0])
            row = db.execute(
                "INSERT OR IGNORE INTO accounts(platform,account) VALUES(?,?)", identity
            )
            if not row.rowcount:
                raise HTTPException(
                    409,
                    "该作品已在监控列表"
                    if account.kind == "work"
                    else "该账号已在监控列表",
                )
            db.execute(
                "INSERT INTO account_display(owner,label,profile_link) VALUES(?,?,?)",
                (row.lastrowid, account.label.strip() or None, link),
            )
            if account.kind == "work":
                db.execute(
                    "INSERT INTO work_targets(owner,post_id) VALUES(?,?)",
                    (row.lastrowid, post),
                )
        return {"ok": True}

    @router.patch("/accounts/{account_id}")
    async def toggle(account_id: int, req: Enabled, request: Request, radar=Depends(resolve)):
        radar.writable()
        with radar.db() as db:
            db.execute("BEGIN IMMEDIATE")
            rules = radar.read_rules(db)
            if req.enabled and not db.execute("SELECT 1 FROM work_targets WHERE owner=?", (account_id,)).fetchone():
                radar.authorize(radar.billing_scope(db, rules), _consent(request), f"enable:{account_id}",
                                paid=rules.automatic and rules.source_mode == "justoneapi")
            if not db.execute(
                "UPDATE accounts SET enabled=? WHERE id=?", (req.enabled, account_id)
            ).rowcount:
                raise HTTPException(404, "账号不存在")
        return {"ok": True}

    @router.delete("/accounts/{account_id}")
    async def remove(account_id: int, radar=Depends(resolve)):
        radar.writable()
        with radar.db() as db:
            db.execute(
                """UPDATE seen SET owner=(
                    SELECT MIN(t.owner) FROM lead_targets t WHERE t.uid=seen.uid AND t.owner<>?
                ) WHERE owner=? AND EXISTS (
                    SELECT 1 FROM lead_targets t WHERE t.uid=seen.uid AND t.owner<>?
                )""",
                (account_id, account_id, account_id),
            )
            db.execute("DELETE FROM accounts WHERE id=?", (account_id,))
        return {"ok": True}

    @router.get("/leads/cleanup")
    async def cleanup_preview(days: Annotated[int, Query(ge=1, le=3650)], radar=Depends(resolve)):
        return {"count": radar.cleanup_older_comments(days)}

    @router.delete("/leads/cleanup")
    async def cleanup_leads(days: Annotated[int, Query(ge=1, le=3650)], radar=Depends(resolve)):
        return {"removed": radar.cleanup_older_comments(days, remove=True)}

    @router.delete("/leads/{uid}")
    async def dismiss(uid: str, radar=Depends(resolve)):
        radar.writable()
        with radar.db() as db:
            db.execute("DELETE FROM leads WHERE uid=?", (uid,))
            db.execute(
                "UPDATE seen SET rule='keep' WHERE uid=? AND rule='pending'", (uid,)
            )
        return {"ok": True}

    @router.post("/accounts/{account_id}/scan")
    async def scan(account_id: int, request: Request, radar=Depends(resolve)):
        return await radar.scan(account_id, consent=_consent(request))

    return router
