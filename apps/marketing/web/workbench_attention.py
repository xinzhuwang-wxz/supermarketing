"""Current-operator views, independent of authorization to execute an action."""

from __future__ import annotations

from secrets import token_urlsafe
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from easel import workbench_attention as attention
from web.business_access import checked_scope, generation

COOKIE = "sm_attention_reader"


class Window(BaseModel):
    accountId: str = Field(max_length=64)
    bindingGeneration: int | None = Field(default=None, ge=0)
    kind: str = Field(default="", max_length=32)
    status: str = Field(default="", max_length=32)
    platform: str = Field(default="", max_length=64)
    queue: Literal["action", "all", "active", "done", "followed", "auto"] = "auto"
    branch: str = Field(default="", max_length=640)
    anchor: str = Field(default="", max_length=640)
    query: str = Field(default="", max_length=256)
    limit: int = Field(default=40, ge=1, le=100)
    cursor: str = Field(default="", max_length=128)
    since: str = Field(default="", max_length=64)
    updatesOnly: bool = False
    receipts: Literal["flat", "group", "history"] = "flat"


class Attention(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requestId: UUID
    accountId: str = Field(max_length=64)
    bindingGeneration: StrictInt | None
    subject: str = Field(min_length=1, max_length=640)
    revision: StrictInt = Field(ge=0)
    action: Literal["follow", "remove", "read", "snooze", "resume", "cadence"]
    seconds: Literal[3600, 86400, 604800] = 86400
    cadence: Literal["immediate", "daily", "weekly"] = "immediate"
    marker: str = Field(default="", max_length=64)


def routes(web):
    router = APIRouter(prefix="/api/operations-inbox")

    def scope(request, response, spec, *, initial=False, optional=False):
        account = spec.accountId
        checked_scope(web, request, account, spec.bindingGeneration)
        response.headers["Cache-Control"] = "no-store"
        token = request.cookies.get(COOKIE)
        if not token or len(token) != 43:
            if optional:
                return None
            if not initial:
                raise HTTPException(409, "本机关注设置已变化，请刷新后重试")
            token = token_urlsafe(32)
            response.set_cookie(COOKIE, token, httponly=True, samesite="strict", path="/api/operations-inbox",
                                secure=request.url.scheme == "https", max_age=365 * 86400)
        return attention.digest([token, account, spec.bindingGeneration])

    @router.get("/attention/summary")
    def summary(request: Request, response: Response, spec: Window = Depends()):
        owner = scope(request, response, spec, optional=True)
        result = attention.notification_counts(web, owner, spec.accountId)
        if generation(web, request, spec.accountId) != spec.bindingGeneration:
            raise HTTPException(409, "读取时绑定已变更，请刷新")
        return dict(result, accountId=spec.accountId, bindingGeneration=spec.bindingGeneration)

    @router.get("/window")
    def read(request: Request, response: Response, spec: Window = Depends()):
        owner = scope(request, response, spec, initial=True)
        result = attention.window(web, owner, spec.accountId, spec.bindingGeneration, spec)
        if generation(web, request, spec.accountId) != spec.bindingGeneration:
            raise HTTPException(409, "读取时绑定已变更，请刷新")
        return dict(result, accountId=spec.accountId, bindingGeneration=spec.bindingGeneration)

    @router.post("/attention")
    def watch(command: Attention, request: Request, response: Response):
        def check():
            return scope(request, response, command)

        result = attention.change(web, check(), command.accountId, command, check)
        check()
        return dict(result, accountId=command.accountId, bindingGeneration=command.bindingGeneration)

    return router
