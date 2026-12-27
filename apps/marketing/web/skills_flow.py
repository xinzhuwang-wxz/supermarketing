"""Local workbench access. The server owns actor, active account and binding."""

from fastapi import APIRouter, HTTPException, Request, Response

from easel import editorial_flow_access, editorial_flow_desk, editorial_flow_feeds
from easel.editorial_flow_chart import series
from easel.operating_accounts_api import selected_account, token_digest
from easel.skills_flow import FlowService


def image_response(image):
    return Response(image.body, media_type=image.media_type,headers={
        "Cache-Control":"no-store",
        "X-Content-Type-Options":"nosniff",
        "Cross-Origin-Resource-Policy":"same-origin",
    })


def routes(web):
    from .skills_flow_handoff import routes as handoff

    router = APIRouter(prefix="/api/skills-flow")
    router.include_router(handoff(web))

    def service(request):
        return FlowService(
            web,
            session=token_digest(request),
            scope=lambda: selected_account(web.OPERATING_ACCOUNTS, request) or "",
        )

    @router.get("")
    def catalog(request: Request, response: Response, accountId: str | None = None):
        response.headers["Cache-Control"] = "no-store"
        if "X-Flow-Grant" in request.headers:
            raise HTTPException(403, "委托只允许从智能体入口运行指定版本")
        flow = service(request)
        return flow.catalog(flow.scope() if accountId is None else accountId)

    @router.get("/trial-image")
    def trial_image(accountId: str, runId: str, actionId: str, request: Request):
        from hashlib import sha256

        from easel import flow_skills, sku_library
        from easel.skills_flow.service import load

        if not accountId or "X-Flow-Grant" in request.headers:
            raise HTTPException(403, "请由当前账号的编辑查看试运行图片")
        flow = service(request)
        generation = flow.account(accountId)
        with flow.db() as db:
            run = load(db, accountId, "run", runId)
        if not run["trial"] or run["bindingGeneration"] != generation or run["source"] != "ui":
            raise HTTPException(403, "请核对试运行账号和绑定")
        step = next((s for s in reversed(run["steps"]) if s["actionId"] == actionId
                     and s["flowId"] == run["flowId"] and s["status"] == "completed"), None)
        pin = run["snapshot"]["nodes"].get(step["nodeId"]) if step else None
        if not pin or pin["kind"] != "skill" or pin["config"].get("skillId") not in {"image-enhance", "meme-generator"}:
            raise HTTPException(404, "该步骤没有图片预览")
        data = step["inputs"]
        try:
            if flow_skills.freeze(pin["config"]) != pin["frozen"]:
                raise ValueError
            with sku_library.connect(flow.root) as db:
                _, raw = flow_skills.source(db, {"accountId": accountId}, data)
            if pin["config"]["skillId"] == "meme-generator":
                png, _, _ = flow_skills.render_meme(raw, flow_skills.text(data, "top"), flow_skills.text(data, "bottom"))
            else:
                png, _, _ = flow_skills.render(raw)
            if sha256(png).hexdigest() != step["output"].get("previewDigest") or flow.account(accountId) != generation:
                raise ValueError
            with sku_library.connect(flow.root) as db:
                flow_skills.source(db, {"accountId": accountId}, data)
        except (ValueError, OSError) as exc:
            raise HTTPException(409, "原图、步骤或试运行结果已变化，请核对后再试") from exc
        return Response(png, media_type="image/png", headers={"Cache-Control": "no-store",
                        "X-Content-Type-Options": "nosniff", "Cross-Origin-Resource-Policy": "same-origin"})

    @router.post("")
    def command(body: dict, request: Request, response: Response, accountId: str = ""):
        response.headers["Cache-Control"] = "no-store"
        if "X-Flow-Grant" in request.headers:
            raise HTTPException(403, "请由当前账号的编辑操作")
        return service(request).execute(accountId, body)

    def editorial(request, response, account_id, operation, data):
        response.headers["Cache-Control"] = "no-store"
        if "X-Flow-Grant" in request.headers:
            raise HTTPException(403, "请由当前经营账号的操作员确认归档和模型权限")
        try:
            return operation(service(request), account_id, data)
        except (OSError, ValueError):
            raise HTTPException(409, "请核对本机归档和授权记录") from None

    @router.get("/editorial")
    def resources(flowId: str, request: Request, response: Response, accountId: str = ""):
        return editorial(request, response, accountId, editorial_flow_access.catalog, flowId)

    @router.post("/editorial")
    def authorize(body: dict, request: Request, response: Response, accountId: str = ""):
        return editorial(request, response, accountId, editorial_flow_access.command, body)

    @router.get("/editorial/profiles")
    def profiles(request: Request, response: Response, accountId: str = ""):
        from easel.editorial_profiles import catalog

        return editorial(request, response, accountId, catalog, None)

    @router.get("/editorial/profile")
    def profile(method: str, request: Request, response: Response, accountId: str = ""):
        from easel.editorial_flow_requirements import sample

        return editorial(request, response, accountId, sample, method)

    @router.get("/editorial/changes")
    def changes(flowId: str, version: int, request: Request, response: Response, accountId: str = ""):
        from easel.editorial_flow_changes import changes as compare

        return editorial(request, response, accountId, compare, (flowId, version))

    @router.post("/editorial/check")
    def check(body: dict, request: Request, response: Response, accountId: str = ""):
        from easel.editorial_flow_images import check as assess

        return editorial(request, response, accountId, assess, body)

    @router.get("/editorial/image")
    def image(
        runId: str,
        waitId: str,
        baseDigest: str,
        sha256: str,
        request: Request,
        response: Response,
        accountId: str = "",
    ):
        from easel.editorial_flow_images import preview

        return image_response(editorial(request, response, accountId, preview, (runId, waitId, baseDigest, sha256)))

    @router.get("/editorial/feeds")
    def feeds(flowId: str, request: Request, response: Response, accountId: str = ""):
        return editorial(request, response, accountId, editorial_flow_feeds.catalog, flowId)

    @router.get("/editorial/returns")
    def returned_image(
        accountId: str, flowId: str, version: int, runId: str, waitId: str,
        editorialRef: str, event: str, revision: int, digest: str, sha256: str,
        request: Request, response: Response,
    ):
        from easel.editorial_flow_returns import preview

        query = dict(
            flowId=flowId, version=version, runId=runId, waitId=waitId,
            editorialRef=editorialRef, event=event, revision=revision, digest=digest, sha256=sha256,
        )
        if set(request.query_params) != {"accountId", *query}:
            raise HTTPException(422, "请从退稿记录打开原图")
        return image_response(editorial(request, response, accountId, preview, query))

    @router.post("/editorial/feeds")
    def feed(body: dict, request: Request, response: Response, accountId: str = ""):
        return editorial(request, response, accountId, editorial_flow_feeds.command, body)

    @router.post("/editorial/daily-hot")
    def selected_public_feeds(body: dict, request: Request, response: Response, accountId: str = ""):
        from easel.editorial_flow_charts_daily import command

        return editorial(request, response, accountId, command, body)

    @router.get("/editorial/desk")
    def desk(flowId: str, request: Request, response: Response, accountId: str = ""):
        return editorial(request, response, accountId, editorial_flow_desk.catalog, flowId)

    @router.post("/editorial/desk")
    def decide(body: dict, request: Request, response: Response, accountId: str = ""):
        return editorial(request, response, accountId, editorial_flow_desk.decide, body)

    @router.post("/editorial/desk/observe")
    def observe(body: dict, request: Request, response: Response, accountId: str = ""):
        return editorial(request, response, accountId, editorial_flow_desk.observe, body)

    @router.post("/editorial/charts")
    def charts(body: dict, request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        if "X-Flow-Grant" in request.headers:
            raise HTTPException(403, "请在工作台选择图表")
        text = body.get("text")
        if not isinstance(text, str) or len(text) > 524288:
            raise HTTPException(422, "请提供一条原文摘录")
        return {"series": series(text)}

    @router.post("/agent")
    def agent(body: dict, request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        grant, _, proof = request.headers.get("X-Flow-Grant", "").partition(".")
        return FlowService(web).delegated(grant, proof, body)

    return router
