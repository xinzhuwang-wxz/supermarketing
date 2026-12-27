"""Explicit, account-scoped recheck of an existing browser draft. Never dispatch."""
from hashlib import sha256
import os
from pathlib import Path
import re

from pydantic import BaseModel, ConfigDict, Field
from fastapi import APIRouter, HTTPException, Query, Request, Response

from easel import account_auth, wechat_browser_readback as readback


PATH = "/api/publish/wechat-oa/operations/{operationId}/readback"
BATCH = "/api/publish/wechat-oa/readbacks"


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operationIds: list[str] = Field(min_length=1, max_length=50)


def named_read_fingerprint(web, account, generation):
    """Local authorization only. The runner independently checks the actual MP subject."""
    context = web.OPERATING_ACCOUNTS.require_live_binding("wechat-oa", account, generation, "browser_draft_read")
    subject = account_auth.verified_subject("wechat-oa", context.subject)
    if (not subject or context.mode != "authentication" or context.account_id != account
            or context.generation != generation or context.platform != "wechat-oa"):
        raise HTTPException(403, "当前公众号原件读取授权无效")
    expected = sha256(("wechat-oa:" + subject).encode()).hexdigest()
    profile = context.directory / "home/.easel-browser-profiles/WeixinMpProfile/Default"
    marker = context.directory / "login/wechat-oa-mp.json"
    try:
        if (not profile.is_dir() or profile.resolve() != profile or marker.resolve() != marker
                or not marker.is_file() or marker.stat().st_nlink != 1):
            raise ValueError
    except (OSError, RuntimeError, ValueError):
        raise HTTPException(409, "当前绑定代次缺少有效的公众号登录资料") from None
    with account_auth.binding_scope(context):
        status = web._mp_login_status()
    if status.get("state") != "success" or status.get("accountFingerprint") != expected:
        raise HTTPException(409, "当前公众号后台登录与绑定主体不符")
    return expected


def router(web):
    routes = APIRouter()

    def run(account, generation, request, response, operations=None, *, refresh=False,
            single=False, cursor=None, limit=50):
        response.headers["Cache-Control"] = "private, no-store"
        if operations and (any(not re.fullmatch("[0-9a-f]{32}", key) for key in operations)
                           or len(set(operations)) != len(operations)):
            raise HTTPException(422, "请提供不重复的原操作号")
        if any(len(request.query_params.getlist(key)) != 1 for key in ("accountId", "bindingGeneration")):
            raise HTTPException(422, "请指定唯一账号和绑定代次")
        web._require_restored_outputs()
        web._require_publication_actor(account, request)
        directory = web.OPERATING_ACCOUNTS
        store = web._publish_store()
        fingerprint = named_read_fingerprint(web, account, generation)

        def recheck():
            web._require_publication_actor(account, request)
            if named_read_fingerprint(web, account, generation) != fingerprint:
                raise HTTPException(409, "当前授权主体发生变化")

        def reader(originals):
            context = directory.require_live_binding("wechat-oa", account, generation, "browser_draft_read")
            base = context.directory / "home" / ".easel-browser-profiles"
            if not base.is_dir() or base.resolve() != context.directory.resolve() / "home" / base.name:
                return "profile"
            with account_auth.binding_scope(context):
                env = account_auth.runner_env({key: os.environ[key] for key in (
                    "PATH", "PLAYWRIGHT_BROWSERS_PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG"
                ) if key in os.environ})
            if Path(env["HOME"]) != base.parent:
                raise ValueError("profile scope")
            return readback.probe(web.SHARED_SCRIPTS / "weixin_mp_readback.py", originals, base, env)

        try:
            if operations is None:
                result = readback.listing(store, account, generation, fingerprint, limit, cursor)
            else:
                originals = [readback.target(store, key) for key in operations]
                for item in originals:
                    if account != item.account:
                        raise HTTPException(403, "请切回原稿所属公众号")
                    if fingerprint != item.fingerprint or generation < item.original_generation:
                        raise HTTPException(409, "当前授权主体或代次与原存稿不符")
                if refresh:
                    result = readback.refresh(store, originals, generation, recheck, reader)
                    if single:
                        if result["failedOperationIds"]:
                            raise HTTPException(409, "核实期间原操作发生变化或无法保存，请核对原存稿。")
                        result = result["items"][0]
                else:
                    result = readback.cached(store, originals[0], generation)
            recheck()
            if not single:
                result.update(accountId=account, bindingGeneration=generation)
            return result
        except FileNotFoundError:
            raise HTTPException(404, "原操作不存在") from None
        except readback.INVALID:
            raise HTTPException(409, "原存稿回执、核实记录或授权无法核对，请保留原操作，勿重复提交。") from None

    @routes.get(PATH)
    def wechat_readback(operationId: str, request: Request, response: Response,
                        accountId: str = Query(min_length=1), bindingGeneration: int = Query(gt=0)):
        return run(accountId, bindingGeneration, request, response, [operationId], single=True)

    @routes.post(PATH)
    def refresh_wechat_readback(operationId: str, request: Request, response: Response,
                                accountId: str = Query(min_length=1), bindingGeneration: int = Query(gt=0)):
        return run(accountId, bindingGeneration, request, response, [operationId], single=True, refresh=True)

    @routes.get(BATCH)
    def list_wechat_readbacks(request: Request, response: Response, accountId: str = Query(min_length=1),
                              bindingGeneration: int = Query(gt=0), limit: int = Query(50, ge=1, le=50),
                              cursor: str | None = Query(None, pattern="^[0-9a-f]{32}$")):
        return run(accountId, bindingGeneration, request, response, limit=limit, cursor=cursor)

    @routes.post(BATCH)
    def refresh_wechat_readbacks(selection: Selection, request: Request, response: Response,
                                 accountId: str = Query(min_length=1), bindingGeneration: int = Query(gt=0)):
        return run(accountId, bindingGeneration, request, response, selection.operationIds, refresh=True)

    return routes
