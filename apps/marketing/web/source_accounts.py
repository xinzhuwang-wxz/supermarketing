"""HTTP adapter for source preferences and account selection."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response

from easel.operating_accounts_api import selected_account, token_digest
from easel.source_accounts import (
    Choice,
    _settings as _settings,
    require_publish_allowed as require_publish_allowed,
    save_choice,
    select_source_account as select_source_account,
    source_overview,
)


def routes(directory, check_live=None):
    router = APIRouter(prefix="/api/source-accounts", tags=["source-accounts"])

    @router.get("")
    def listing(request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return {
            **source_overview(directory, check_live),
            "active": selected_account(directory, request),
        }

    @router.get("/resolve/{platform}")
    def resolve(platform: str, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return select_source_account(directory, platform, check_live)

    @router.put("/{account_id}")
    def save(account_id: UUID, request: Request, choice: Choice):
        key = str(account_id)
        if selected_account(directory, request) != key:
            raise HTTPException(403, "只可调整当前选中的经营账号")
        return save_choice(directory, token_digest(request), key, choice)

    return router
