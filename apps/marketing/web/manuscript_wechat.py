"""Read-only lookup of independently approved WeChat works for a manuscript."""

from hashlib import sha256

from fastapi import APIRouter, HTTPException, Query, Request, Response

from easel.manuscripts import variant_by_id
from easel.operating_accounts_api import selected_account
from easel.wechat_channel_media import channel_assets
from easel.wechat_draft_preparations import approved_html
from web.manuscript_extensions import require_source
from web.manuscripts import Content, ManuscriptAPI


def _same_article(variant: dict, approved: dict) -> bool:
    """Require exact native Markdown and the cover followed by every inline image in order."""
    if approved["format"] != "article" or variant["title"] != approved["title"] or variant["tags"].strip():
        return False
    body = next((f for f in approved["files"] if f["key"] == "body" and f["mime"] == "text/markdown"), None)
    if not body or sha256(body["content"]).hexdigest() != body["sha256"]:
        return False
    if body["content"] != variant["body"].encode("utf-8"):
        return False
    preview = approved_html(approved, channel=True)
    assets = channel_assets(preview["content"], approved["files"])
    return variant["mediaHashes"] == [assets["coverSha256"], *[image["sha256"] for image in assets["images"]]]


def _blocked(reason: str) -> dict:
    return {"eligible": False, "reason": reason, "matches": []}


def routes(web) -> APIRouter:
    """Find existing approvals. Never create a work, approve content or dispatch a draft."""
    router = APIRouter(prefix="/api/manuscripts", tags=["manuscripts"])
    api = ManuscriptAPI(web)

    @router.get("/{key}/variants/{variant_id}/wechat-preparation")
    def lookup(key: str, variant_id: str, request: Request, response: Response, revision: int = Query(ge=1)):
        response.headers["Cache-Control"] = "no-store"
        with api._store() as db:
            item = db.get(key)
            db.require_latest(item)
            require_source(item)
            variant = variant_by_id(item, variant_id, revision)
            api._guard_variant(item, variant, request)
        if variant["platform"] != "wechat-oa" or variant["format"] != "article":
            return _blocked("仅公众号文章可准备公众号草稿。")
        if variant["status"] == "draft" or not variant["reviewedAt"]:
            return _blocked("请先人工审核当前稿件。")
        account = variant["accountId"]
        if not account:
            return _blocked("请先为公众号文章选择经营账号。")
        calendar = web.CREATIVE_CALENDAR
        directory = calendar.directory
        if selected_account(directory, request) != account:
            return _blocked("请在经营账号中选中此稿件对应的公众号，再核对草稿授权。")
        if calendar.recovery_read_only():
            return _blocked("当前实例的已审作品排期仅供查看。")
        generation = directory.get(account)["bindingGeneration"]
        if variant.get("publishTargetChosen") and variant["publishTargetGeneration"] != generation:
            return _blocked("公众号绑定已变更，请重新确认发布目标。")
        try:
            directory.wechat_draft_preparation_scope(account, generation)
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
            return _blocked("此公众号尚无可核对的草稿授权，可导出交接包到官方后台操作。")
        current = api._content(Content(title=variant["title"], body=variant["body"], media=variant["media"]))
        if current["mediaHashes"] != variant.get("mediaHashes", []):
            return _blocked("素材文件已被替换，请重新保存并审核。")
        matches = []
        for entry in calendar.catalog(account):
            if entry["title"] != variant["title"]:
                continue
            try:
                approved = calendar.creatives.approved_package(
                    account, entry["workId"], entry["versionId"], entry["reviewId"]
                )
                if _same_article(variant, approved):
                    matches.append({**entry, "generation": generation})
            except HTTPException as exc:
                if exc.status_code not in (403, 404, 409, 422):
                    raise
            except ValueError:
                # A malformed channel preview cannot identify an eligible work.
                continue
        if not matches:
            return _blocked(
                "未找到同账号下正文、封面及配图一致且具备对外授权的整体已审作品。可导出交接包，或在作品管理中完成制作和整体审批。"
            )
        return {
            "eligible": True,
            "reason": "已匹配现有审批，仍需核对渠道稿和素材。尚未写入公众号。",
            "matches": matches,
        }

    return router
