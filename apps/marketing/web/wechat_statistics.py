"""Named-account only. GET resolves local evidence, POST explicitly opens one article report."""

from uuid import UUID
from hashlib import sha256

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictBool

from easel import feedback_wechat_statistics as stats
from web import wechat_readback

PATH = "/api/feedback/publications/{publicationId}/wechat-statistics"


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accountId: UUID
    bindingGeneration: StrictInt = Field(gt=0)
    requestId: UUID
    refresh: StrictBool = False
    days: StrictInt = Field(default=7, ge=1, le=31)


def router(web):
    routes = APIRouter()
    directory = web.OPERATING_ACCOUNTS

    def actor(account, generation, request):
        web._require_restored_outputs()
        web._require_publication_actor(account, request)
        selected = directory.get(account)
        if selected["platform"] != "wechat-oa" or selected["bindingGeneration"] != generation:
            raise HTTPException(409, "请切回原公众号及对应绑定代次")

    def access(account, generation, request, pub):
        actor(account, generation, request)
        try:
            context = directory.require_live_binding("wechat-oa", account, generation, "collect")
        except HTTPException as error:
            raise HTTPException(error.status_code, "需要本代公众号的统计读取授权（collect）。" + str(error.detail)) from None
        try:
            fingerprint = wechat_readback.named_read_fingerprint(web, account, generation)
        except HTTPException as error:
            raise HTTPException(error.status_code, "需要本代公众号的原件读取权限与本人登录。" + str(error.detail)) from None
        original = web._verified_feedback_operation(account, pub["operationId"])
        if (fingerprint != sha256(("wechat-oa:" + context.subject).encode()).hexdigest()
                or original.get("bindingGeneration") != generation
                or any(pub.get(key) != original.get(key) for key in (
                    "accountId", "platform", "operationId", "platformWorkId", "actualTitle", "workLink",
                    "originalGeneration", "payloadSha256", "publishedAt", "platformVerification",
                ))):
            raise HTTPException(409, "当前核实结果与关联作品不一致，请核对原操作")
        with directory.db() as db:
            stats.preferences(db, account)
        return context, fingerprint

    @routes.get(PATH)
    def history(publicationId: UUID, accountId: UUID, request: Request, response: Response,
                bindingGeneration: int = Query(gt=0), days: int = Query(7, ge=1, le=31),
                requestId: UUID | None = None):
        response.headers["Cache-Control"] = "private, no-store"
        account, pid = str(accountId), str(publicationId)
        actor(account, bindingGeneration, request)
        pub = stats.publication(directory, account, bindingGeneration, pid)
        reason = ""
        try:
            access(account, bindingGeneration, request, pub)
        except HTTPException as error:
            reason = str(error.detail)
        start, end = stats.dates(days)
        rows = [] if reason else stats.history(directory, account, bindingGeneration, pid, str(requestId) if requestId else None)
        actor(account, bindingGeneration, request)
        with directory.db() as db:
            settings = stats.preferences(db, account) if not reason else {}
        return dict(accountId=account, bindingGeneration=bindingGeneration, publicationId=pid,
                    start=start, end=end, days=days, items=rows, blockedReason=reason,
                    maxPages=stats.MAX_PAGES, policy=settings, reuseSeconds=stats.REUSE_SECONDS, timeoutSeconds=stats.TIMEOUT)

    @routes.post(PATH)
    def collect(publicationId: UUID, body: Selection, request: Request, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        account, generation, pid = str(body.accountId), body.bindingGeneration, str(publicationId)
        actor(account, generation, request)
        pub = stats.publication(directory, account, generation, pid)
        result = stats.collect(
            directory, account, generation, pub, body.days, str(body.requestId),
            lambda: access(account, generation, request, pub),
            lambda context, fingerprint, start, end: stats.runner(
                web.SHARED_SCRIPTS / "weixin_mp_article_stats.py", context, fingerprint, pub, start, end,
            ), refresh=body.refresh,
        )
        actor(account, generation, request)
        if result["reading"]:
            access(account, generation, request, pub)
        return result

    return routes
