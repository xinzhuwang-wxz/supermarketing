"""Bind existing authentication handlers to an operator-selected account generation."""
import asyncio
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
import json
import os
import sys
from pathlib import Path
from uuid import UUID, uuid4
from urllib.parse import urlencode
from weakref import WeakValueDictionary

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from .operating_accounts import BindingContext, verified_subject
from .harnesses.store import write_json
from .file_lock import FileLock

_scope: ContextVar[BindingContext | None] = ContextVar("platform_auth_scope", default=None)


_validate = ContextVar("platform_auth_recheck", default=None)


@contextmanager
def binding_scope(context: BindingContext, validator=None):
    token = _scope.set(context)
    check = _validate.set(validator)
    try:
        yield
    finally:
        _scope.reset(token)
        _validate.reset(check)


def begin_identity_check():
    """A missing answer, including interruption, must not restore a previous positive."""
    scope = _scope.get()
    if not scope:
        return None
    attempt = uuid4().hex
    try:
        with FileLock(scope.directory / "identity-state.lock"):
            write_json(scope.identity_hold, {"attempt": attempt})
    except OSError:
        raise HTTPException(409, "无法保存核验状态，请检查本机账号目录后重试") from None
    return attempt


def confirm_subject(platform, observed, attempt):
    scope = _scope.get()
    if not scope:
        return
    validator = _validate.get()
    if validator and validator() != scope:
        raise HTTPException(409, "核验期间账号绑定已变化，请刷新账号后重新核验")
    expected = verified_subject(platform, scope.subject)
    actual = verified_subject(platform, observed)
    if platform == "toutiao":
        raise HTTPException(502, "头条当前只返回页面登录状态和昵称，无法核实本人编号。可继续本地制作和人工回填。")
    if scope.platform != platform or not expected:
        raise HTTPException(502, "授权主体缺少可核验的原始账号标识，请本机管理员核对授权后重新绑定")
    if not actual:
        raise HTTPException(502, "平台未返回可核验的本人标识，请确认登录会话后重试校验")
    if expected != actual:
        raise HTTPException(409, "扫码账号与经营账号绑定不一致，请退出本次会话后换用绑定的账号")
    try:
        path = scope.identity_hold
        with FileLock(scope.directory / "identity-state.lock"):
            if not attempt or path.is_symlink() or json.loads(path.read_text()) != {"attempt": attempt}:
                raise ValueError
            path.unlink()
    except (ValueError, OSError):
        raise HTTPException(409, "核验任务已变化，请重新校验本人身份") from None


def pending_identity():
    scope = _scope.get()
    return bool(scope and os.path.lexists(scope.identity_hold))


def login_progress(status, *, verified=False):
    if scoped() and status.get("state") == "success":
        safe = {key: value for key, value in status.items() if key != "accountFingerprint"}
        if verified and not pending_identity():
            return {**safe, "message": "平台本人身份与绑定一致"}
        return {**safe, "state": "unverified", "message": "登录已完成，正在核对平台本人身份"}
    return status


def scoped_path(default, relative):
    scope = _scope.get()
    return scope.directory / relative if scope else default


def cache_key(platform):
    scope = _scope.get()
    return (scope.account_id, scope.generation, platform) if scope else platform


def scoped():
    return _scope.get() is not None


def scoped_subject():
    scope = _scope.get()
    return scope.subject if scope else None


def visible_platform(platform):
    scope = _scope.get()
    return scope is None or scope.platform == platform


def runner_env(env):
    scope = _scope.get()
    if scope:
        root = scope.directory
        home = root / "home"
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Keep the installed browser executable accessible with a private runner HOME.
        if "PLAYWRIGHT_BROWSERS_PATH" not in env:
            if sys.platform == "darwin":
                cache = Path.home() / "Library/Caches/ms-playwright"
            elif os.name == "nt":
                cache = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ms-playwright"
            else:
                cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home()/".cache")) / "ms-playwright"
            env["PLAYWRIGHT_BROWSERS_PATH"] = str(cache)
        env.update(HOME=str(home), USERPROFILE=str(home), SUPERMARKETING_WECHAT_AUTH_DIR=str(root))
    return env


def legacy_selection(request):
    path = request.url.path
    if path != "/api/accounts" and not path.startswith(("/api/accounts/", "/api/login/", "/api/logout/")):
        return None
    params = request.query_params
    if not ("accountId" in params or "bindingGeneration" in params):
        return None
    try:
        account = UUID(params.get("accountId", ""))
        generation = int(params.get("bindingGeneration", ""))
        if generation < 0:
            raise ValueError
    except ValueError:
        return JSONResponse({"detail": "经营认证须指定有效账号及绑定代次"}, status_code=422)
    rest = urlencode([(k, v) for k, v in params.multi_items() if k not in {"accountId", "bindingGeneration"}])
    target = f"/api/operating-accounts/{account}/auth/{generation}" + path.removeprefix("/api")
    return RedirectResponse(target + ("?" + rest if rest else ""), status_code=307)


_command_locks = WeakValueDictionary()


def command_lock(account, generation):
    return _command_locks.setdefault((str(account), generation), asyncio.Lock())


def routes(directory, active, handlers):
    router = APIRouter(prefix="/{account_id}/auth/{generation}")

    def authorize(action, external=False):
        async def dependency(account_id: UUID, generation: int, request: Request):
            selected = str(account_id)
            lock = command_lock(selected, generation) if external else nullcontext()
            async with lock:
                if active(request) != selected:
                    raise HTTPException(403, "当前所选经营账号与请求不同")
                context = directory.resolve(selected, generation, action)
                platform = request.path_params.get("platform")
                if platform is not None and context.platform != platform:
                    raise HTTPException(403, "绑定与目标平台不同")
                if external and context.mode != "authentication":
                    raise HTTPException(403, "当前绑定没有真实认证动作授权")
                with binding_scope(context, lambda: directory.resolve(selected, generation, action)):
                    yield
        return dependency

    for path, method, action, external, endpoint in handlers:
        router.add_api_route(path, endpoint, methods=[method], dependencies=[Depends(authorize(action, external))])

    @router.get("/qr/{platform}", dependencies=[Depends(authorize("identity"))])
    def qr(platform: str, mp: bool = False):
        context = _scope.get()
        filename = "wechat-oa-mp.png" if mp and platform == "wechat-oa" else platform + ".png"
        path = context.directory / "login" / filename
        if not path.is_file():
            raise HTTPException(404, "二维码尚未就绪")
        return FileResponse(path, media_type="image/png", headers={"Cache-Control":"no-store"})
    return router
