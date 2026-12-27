import os
from fastapi import APIRouter, HTTPException, Request, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from .legacy_import import LegacyImport


class Claim(BaseModel):
    accountId: str | None = None
    reason: str = Field(min_length=1, max_length=1200)


def routes(accounts, active):
    store = LegacyImport(accounts)
    router = APIRouter(prefix="/legacy")

    @router.get("/status")
    def status():
        return {
            "configured": bool(os.getenv("SUPERMARKETING_LEGACY_SNAPSHOT")),
            "progress": store.status(),
        }

    @router.post("/start")
    def start():
        return store.start()

    @router.post("/{batch}/resume")
    def resume(batch: str, limit: int = Query(default=20, ge=1, le=100)):
        return store.step(batch, limit)

    @router.post("/{batch}/audit")
    def audit(batch: str):
        return store.audit(batch)

    @router.get("/references")
    def listing(
        request: Request,
        q: str = Query(default="", max_length=2000),
        offset: int = Query(default=0, ge=0),
    ):
        account = active(request)
        return {
            **store.listing(q, offset, account),
            "accountId": account,
            "accountName": accounts.get(account)["displayName"] if account else None,
        }

    @router.post("/references/{ref}/claim")
    def claim(ref: str, body: Claim, request: Request):
        account = active(request)
        if body.accountId is not None and body.accountId != account:
            raise HTTPException(409, "经营账号已切换，请刷新记录并重新核对归属")
        return store.claim(ref, account, body.reason)

    @router.get("/references/{ref}/original")
    def original(ref: str, request: Request):
        account = active(request)
        if not account:
            raise HTTPException(403, "请选择已认领整份原件的经营账号")
        path, name = store.original(ref, account)
        return FileResponse(
            path,
            filename=name,
            media_type="application/octet-stream",
            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
        )

    return router
