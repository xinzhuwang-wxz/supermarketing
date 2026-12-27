"""Explicitly connect a reviewed calendar declaration to an immutable feedback snapshot."""

from datetime import date
from hashlib import sha256
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from easel.dispatch_authority import has_table, readonly
from easel.feedback_observations import Feedback, checksum
from easel.manual_deliveries import specific_work_link
from easel.operating_accounts import verified_subject
from easel.manuscript_edits import get_edit_history, has_open_conflict
from easel.operating_accounts_api import selected_account
from easel.source_accounts import require_publish_allowed
from web.manuscript_calendar import CALENDAR_RECEIPT
from web.output_access import variant_generation


class Declaration(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    accountId: UUID
    bindingGeneration: StrictInt
    revision: StrictInt
    fingerprint: str
    source: Literal["simulation", "manual"]
    confirmed: Literal[True]
    evidence: str = Field(min_length=1, max_length=2000)


def reviewed_revision(item, row):
    if not row.get("reviewedAt") or not row.get("body", "").strip():
        return None
    snapshots = get_edit_history(item, row["id"])["snapshots"]
    current = snapshots[str(row["revision"])]
    if any(row.get(k) != value for k, value in current.items()):
        return None
    ignored = {"revision", "status", "updatedAt"}
    return next((v["revision"] for v in snapshots.values()
                 if v.get("status") == "reviewed" and v["revision"] < row["revision"]
                 and all(v.get(k) == current.get(k) for k in (set(v) | set(current)) - ignored)), None)


def candidate(item, row, account):
    generation = variant_generation(row)
    reviewed = reviewed_revision(item, row)
    reason = ""
    if generation is None or generation != account["bindingGeneration"] or row["platform"] != account["platform"]:
        reason = "原稿缺少一致的账号或绑定代次，请回原账号另存并审核"
    elif has_open_conflict(item, row["id"]):
        reason = "请回原稿处理协作冲突"
    elif not reviewed or row.get("requestOnly"):
        reason = "找不到与本版内容一致的审核记录，请回原稿另存并审核"
    elif not row.get("url"):
        reason = "请在日历补齐作品链接"
    else:
        try:
            specific_work_link(row["platform"], row["url"])
            if date.fromisoformat(row["date"]) > date.today():
                reason = "登记日期尚未到达，请核对日历日期"
        except HTTPException as exc:
            reason = exc.detail
        except ValueError:
            reason = "请在日历核对登记日期"
    data = dict(manuscriptId=item["id"], manuscriptVariantId=row["id"], manuscriptRevision=row["revision"],
                reviewedRevision=reviewed, reviewedAt=row.get("reviewedAt"), accountId=account["accountId"],
                bindingGeneration=generation, platform=row["platform"], actualTitle=row["title"] or item["title"],
                workLink=row.get("url"), manualPublishedOn=row["date"])
    return {**data, "reason": reason, "fingerprint": checksum([data, row.get("body"), row.get("mediaHashes")])}


def register(router, api):
    directory = api.web.OPERATING_ACCOUNTS

    def owner(request, account, generation):
        if selected_account(directory, request) != str(account):
            raise HTTPException(403, "请切回稿件所属经营账号")
        current = directory.get(str(account))
        if current["bindingGeneration"] != generation:
            raise HTTPException(409, "账号绑定已变化，请刷新后核对原版本")
        return current

    def live(account):
        if not account["bound"]:
            raise HTTPException(409, "此账号尚未绑定平台身份")
        require_publish_allowed(directory, account["accountId"])
        context = directory.require_live_binding(account["platform"], account["accountId"], account["bindingGeneration"], "identity")
        context.check_session("manual_declaration")
        if not verified_subject(account["platform"], account.get("subject")):
            raise HTTPException(409, "缺少可核对的平台身份")

    @router.get("/calendar-feedback")
    def listing(request: Request, accountId: UUID, generation: int):
        account = owner(request, accountId, generation)
        rows = []
        with api._store() as store:
            for item in api.visible(store.list(), request):
                for row in item["variants"]:
                    if (row.get("accountId") == str(accountId) and row.get("status") == "published"
                            and row.get("receiptSource") == CALENDAR_RECEIPT):
                        rows.append(candidate(item, row, account))
        with readonly(directory.root / "signals.sqlite3") as db:
            if has_table(db, "feedback_manuscript_publication"):
                known = {(r[0], r[1]): r[2] for r in db.execute(
                    "SELECT variant,revision,id FROM feedback_manuscript_publication WHERE account=?", (str(accountId),))}
                for row in rows:
                    row["publicationId"] = known.get((row["manuscriptVariantId"], row["manuscriptRevision"]))
        reason = ""
        try:
            live(account)
        except HTTPException as exc:
            reason = exc.detail
        owner(request, accountId, generation)
        return {"entries": rows, "manualBlock": reason, "accountName": account["displayName"],
                "subject": account["subject"] if not reason else ""}

    @router.post("/{key}/variants/{variant_id}/calendar-feedback")
    def confirm(key: str, variant_id: str, req: Declaration, request: Request):
        from web.manuscripts import Content

        def verify():
            account = owner(request, req.accountId, req.bindingGeneration)
            if req.source == "manual":
                live(account)
            return account

        account = verify()
        with api._store() as store, store.media_lock(), store.edit(key) as item:
            row = next((v for v in item["variants"] if v["id"] == variant_id), None)
            if not row or row.get("accountId") != str(req.accountId):
                raise HTTPException(404, "当前账号未找到这份平台稿")
            api._require_variant_owner(item, row, request)
            if row.get("status") != "published" or row.get("receiptSource") != CALENDAR_RECEIPT:
                raise HTTPException(409, "请先从日历人工登记发表，渠道回执请关联原操作")
            data = candidate(item, row, account)
            if reason := data.pop("reason"):
                raise HTTPException(409, reason)
            if row["revision"] != req.revision or data["fingerprint"] != req.fingerprint:
                raise HTTPException(409, "日历登记或审核依据已变化，请重新核对版本、日期与链接")
            current = api._content(Content(title=row["title"], body=row["body"], media=row["media"]))
            if current["mediaHashes"] != row.get("mediaHashes", []):
                raise HTTPException(409, "审核后素材已变更，请另存新版本重新审核")
            digest = sha256(row["body"].encode()).hexdigest()
            snapshot = dict(data, source=req.source, evidence=req.evidence, sameAsDelivered=True,
                            deliveredTitle=data["actualTitle"], actualText=row["body"], actualBodySha256=digest,
                            deliveredBodySha256=digest, mediaHashes=row.get("mediaHashes", []),
                            declaredSubject=account["subject"] if req.source == "manual" else None)
            feedback = Feedback(directory, lambda p, link: api.web._calendar_ops().published_work_key(p, link))
            return feedback.publish_manuscript(str(req.accountId), snapshot, verify)
