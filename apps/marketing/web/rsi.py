"""Local human controls for scoped workflow improvement."""

from fastapi import APIRouter, HTTPException, Request, Response

from easel.operating_accounts_api import selected_account, token_digest
from easel.rsi_publication import preview
from easel.rsi_flow import read_trace, request as rsi_request
from easel.skills_flow import FlowService


def routes(web):
    router = APIRouter(prefix="/api/rsi")

    def service(request):
        if "X-Flow-Grant" in request.headers:
            raise HTTPException(403, "流程委托不包含试验管理与审批权限")
        return FlowService(
            web,
            session=token_digest(request),
            scope=lambda: selected_account(web.OPERATING_ACCOUNTS, request) or "",
        )

    @router.get("")
    def catalog(
        request: Request, response: Response, accountId: str, flowId: str, version: int | None = None
    ):
        response.headers["Cache-Control"] = "no-store"
        return rsi_request(service(request), accountId, flowId, version)

    @router.get("/work-source")
    def source(
        request: Request, response: Response, accountId: str, bindingGeneration: int,
        publicationId: str, reportId: str, observationId: str,
    ):
        response.headers["Cache-Control"] = "no-store"
        return preview(service(request), accountId, bindingGeneration, dict(
            publicationId=publicationId, reportId=reportId, observationId=observationId,
        ))

    @router.get("/trace")
    def trace(
        request: Request, response: Response, accountId: str, flowId: str, version: int, experimentId: str | None = None
    ):
        response.headers["Cache-Control"] = "no-store"
        return read_trace(service(request), accountId, flowId, version, experimentId)

    @router.post("")
    def command(request: Request, response: Response, accountId: str, flowId: str, body: dict):
        response.headers["Cache-Control"] = "no-store"
        return rsi_request(service(request), accountId, flowId, body=body)

    return router
