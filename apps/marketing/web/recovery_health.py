"""On-demand, local-only recovery facts. No path, evidence or command accepted."""

from threading import Lock

from fastapi import APIRouter, HTTPException, Request, Response

from easel.runtime_control import runtime_directory
from easel.operating_accounts_api import selected_scope


def routes(web):
    router = APIRouter()
    checking = Lock()

    @router.get("/api/operating-accounts/recovery-health")
    def recovery_health(request: Request, response: Response):
        from easel.recovery_health import UNAVAILABLE, inspect_recovery

        response.headers["Cache-Control"] = "private, no-store"
        if request.query_params:
            raise HTTPException(422, "只能检查当前实例，不能指定其他目录或账号")
        if any(key in request.headers for key in ("X-Flow-Grant", "X-Editorial-Grant")):
            raise HTTPException(403, "请使用本机操作员工作台")
        if request.headers.get("sec-fetch-site") == "cross-site":
            raise HTTPException(403, "请从本机工作台检查恢复状态")
        if not checking.acquire(blocking=False):
            raise HTTPException(409, "本机正在核对归档，请稍后再试")
        try:
            root = web.OPERATING_ACCOUNTS.root
            selected = selected_scope(root, request)
            result = inspect_recovery(runtime_directory(), root, web.OUTPUTS_DIR, selected)
            if selected_scope(root, request) != selected:
                raise HTTPException(409, "账号或绑定已变化，请重新检查")
            return result
        except HTTPException:
            raise
        except UNAVAILABLE:
            raise HTTPException(503, "无法核对本机控制记录，请由管理员检查原挂载") from None
        finally:
            checking.release()

    return router
