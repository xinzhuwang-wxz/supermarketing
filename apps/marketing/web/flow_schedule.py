"""The active account owns schedule commands; the local Web lifespan owns polling."""

import asyncio
from contextlib import asynccontextmanager
import logging

from fastapi import APIRouter, HTTPException, Request, Response

from easel import editorial_flow_cost as cost
from easel.flow_schedule import FlowSchedules
from easel.operating_accounts_api import selected_account
from easel.skills_flow import FlowService


def routes(web):
    @asynccontextmanager
    async def lifespan(_app):
        stop = asyncio.Event()

        async def poll():
            while not stop.is_set():
                try:
                    await asyncio.to_thread(FlowSchedules(web).tick)
                except Exception as exc:
                    logging.getLogger(__name__).warning(
                        "Workflow schedule check unavailable (%s)", type(exc).__name__
                    )
                try:
                    await asyncio.wait_for(stop.wait(), 15)
                except asyncio.TimeoutError:
                    pass

        worker = asyncio.create_task(poll())
        try:
            yield
        finally:
            stop.set()
            await worker

    router = APIRouter(prefix="/api/skills-flow", lifespan=lifespan)

    def service(request, account):
        def scope():
            return selected_account(web.OPERATING_ACCOUNTS, request) or ""

        if scope() != account:
            raise HTTPException(403, "请切换至工作流所属账号")
        return FlowSchedules(web, FlowService(web, scope=scope))

    @router.get("/notifications/{mid}")
    def notification(mid: str, request: Request, response: Response):
        from easel.editorial_receipts import readers
        from .manuscripts import ManuscriptAPI

        api = ManuscriptAPI(web)
        with api._store() as store:
            item = store.get(mid)
            api._require_owner(item, request)
            version = next((v for v in reversed(item["variants"]) if v["platform"] == "wechat-oa"), None)
            if not version:
                raise HTTPException(404, "未找到公众号稿件")
            api._require_variant_owner(item, version, request)
        response.headers["Cache-Control"] = "no-store"
        reader = readers(web)
        return dict(status=reader.notification(mid), events=getattr(reader, "notification_history", dict)().get(mid, []))

    @router.get("/production/{schedule_id}/trace")
    def production(schedule_id: str, request: Request, response: Response, accountId: str):
        from .calendar_production import production_trace

        response.headers["Cache-Control"] = "no-store"
        return production_trace(web, service(request, accountId), accountId, schedule_id, request)

    @router.get("/{flow_id}/schedule")
    def read(flow_id: str, request: Request, response: Response, accountId: str = ""):
        response.headers["Cache-Control"] = "no-store"
        return service(request, accountId).get(accountId, flow_id)

    @router.post("/{flow_id}/schedule")
    def update(flow_id: str, body: dict, request: Request, response: Response, accountId: str = ""):
        response.headers["Cache-Control"] = "no-store"
        return service(request, accountId).command(accountId, flow_id, body)

    @router.get("/{flow_id}/schedule/costs")
    def costs(flow_id: str, request: Request, response: Response, accountId: str = ""):
        response.headers["Cache-Control"] = "no-store"
        return cost.listing(service(request, accountId), accountId, flow_id)

    @router.post("/{flow_id}/schedule/costs")
    def record_cost(flow_id: str, body: dict, request: Request, response: Response, accountId: str = ""):
        response.headers["Cache-Control"] = "no-store"
        return cost.record(service(request, accountId), accountId, flow_id, body)

    return router
