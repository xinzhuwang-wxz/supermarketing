"""Read-only task summaries for the workbench and authorized clients."""

from fastapi import APIRouter, HTTPException, Query, Request, Response

from easel import operations_inbox
from web.business_access import generation as generation


def routes(web):
    router = APIRouter(tags=["operations"])

    def checked(request, response, account, before, result):
        if generation(web, request, account) != before:
            raise HTTPException(409, "账号绑定已变更，请刷新任务列表")
        response.headers["Cache-Control"] = "no-store"
        return {**result, "accountId": account, "bindingGeneration": before}

    @router.get("/api/operations-inbox")
    def read(
        request: Request,
        response: Response,
        accountId: str = Query(max_length=64),
        kind: str = Query(default="", max_length=24),
        query: str = Query(default="", max_length=256),
    ):
        """Query the active account or the unassigned workspace. This does not resume jobs."""
        before = generation(web, request, accountId)
        result = operations_inbox.entries(web, accountId, kind=kind, query=query)
        return checked(request, response, accountId, before, result)

    @router.get("/api/operations-inbox/manuscripts/{source}/{variant}")
    def preview(
        source: str,
        variant: str,
        request: Request,
        response: Response,
        accountId: str = Query(max_length=64),
        revision: int = Query(ge=1),
    ):
        """Only the selected version gets an excerpt, using the same ownership checks as its editor."""
        from web.manuscript_extensions import missing_cover
        from web.manuscripts import ManuscriptAPI, digest

        before = generation(web, request, accountId)
        api = ManuscriptAPI(web)
        with api._store() as store:
            item = store.get(source)
            api._require_owner(item, request, history=True)
            version = next((v for v in item["variants"] if v["id"] == variant), None)
            if (
                not version
                or (version.get("accountId") or "") != accountId
                or version.get("creationAccountId") not in (None, "", accountId)
            ):
                raise HTTPException(404, "当前账号下没有这份稿件")
            if "editorialGeneration" in version:
                api._editorial_account(
                    version["platform"],
                    accountId,
                    version["editorialGeneration"],
                    request,
                )
            if version["revision"] != revision:
                raise HTTPException(409, "稿件版本已变化，请刷新任务")
            body = version["body"].strip()
            result = {
                "id": variant,
                "revision": revision,
                "excerpt": body[:220],
                "truncated": len(body) > 220,
            }
            if (
                version["format"] in ("article", "image")
                and version.get("media")
                and version.get("mediaHashes")
            ):
                relative = version["media"][0]
                try:
                    file = web._safe_output_path(relative, request)
                    if (
                        file.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
                        and file.stat().st_size <= 4 * 1024**2
                    ):
                        if digest(file) == version["mediaHashes"][0]:
                            result.update(
                                image=relative,
                                role="正文图"
                                if missing_cover(item, version)
                                else "封面",
                            )
                        else:
                            result["imageIssue"] = "配图与保存版本不符，请在工作室核对"
                except (HTTPException, OSError):
                    result["imageIssue"] = "当前配图暂不可用，请在工作室核对"
        web._require_restored_outputs()
        return checked(request, response, accountId, before, result)

    from web import workbench_attention

    router.include_router(workbench_attention.routes(web))
    return router
