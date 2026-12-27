"""Freeze an approved article and its target for a later scoped draft operation."""

from hashlib import sha256
from datetime import datetime, timezone
import json
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .effect_recovery import canonical
from .recovery_fence import running_writer
from .wechat_draft_reader import draft_content_digest


class PrepareDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intentId: UUID
    workId: UUID
    versionId: UUID
    reviewId: UUID
    generation: int = Field(ge=1, strict=True)
    coverMediaId: str = Field(min_length=1, max_length=512, pattern=r"^[A-Za-z0-9_-]+$")
    channelMediaUrls: dict[str, str] | None = Field(default=None, max_length=30)
    omitAv: bool = False


class ReviewChannelDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draftContentSha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reviewer: str = Field(min_length=1, max_length=120)
    mediaAttested: bool = Field(default=False, strict=True)
    omissionsAccepted: bool = Field(default=False, strict=True)


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS wechat_draft_preparation(
        id TEXT PRIMARY KEY, account TEXT NOT NULL, work TEXT NOT NULL, body TEXT NOT NULL)""")
    db.execute("""CREATE INDEX IF NOT EXISTS wechat_draft_preparation_work
        ON wechat_draft_preparation(account,work)""")
    db.execute("""CREATE TABLE IF NOT EXISTS wechat_draft_preparation_intent(
        account TEXT NOT NULL, intent TEXT NOT NULL, preparation TEXT NOT NULL,
        PRIMARY KEY(account,intent))""")
    db.execute("""CREATE TABLE IF NOT EXISTS wechat_channel_review(
        preparation TEXT PRIMARY KEY, digest TEXT NOT NULL, reviewer TEXT NOT NULL, at TEXT NOT NULL)""")


def view(preparation_id, body, problem="", review=None):
    channel = body.get("channel")
    return {
        "preparationId": preparation_id, "workId": body["workId"],
        "versionId": body["versionId"], "reviewId": body["reviewId"],
        "generation": body["generation"], "draftContentSha256": body["draftContentSha256"],
        "coverMediaId": body["coverMediaId"],
        "state": "invalid" if problem else "review_pending" if channel and not review else "prepared",
        "reason": problem or ("渠道稿待复审。" if channel and not review else "已固定本地草稿内容和目标绑定，可查看与核对。"),
        **({"channel": True, "omissions": channel["omissions"]} if channel else {}),
    }


def approved_html(approved, *, channel=False):
    preview = next((f for f in approved["files"] if f["key"] == "preview" and f["mime"] == "text/html"), None)
    limit = (32 if channel else 1) * 1024 * 1024
    if not preview or not isinstance(preview["content"], bytes) or len(preview["content"]) > limit:
        raise HTTPException(422, "当前已审作品缺少可准备的 HTML 预览。")
    if sha256(preview["content"]).hexdigest() != preview["sha256"]:
        raise HTTPException(409, "已审 HTML 预览的摘要不匹配。")
    return preview


def payload_for(approved, preview, cover_id, channel=None):
    from .wechat_channel_media import render_channel_html
    from .wechat_draft_writer import validate_draft_media

    payload = {"articles": [{
        "title": approved["title"],
        "content": (render_channel_html(preview["content"], approved["files"], channel["images"], channel["omitAv"])
                    if channel else preview["content"].decode("utf-8")),
        "thumb_media_id": cover_id,
    }]}
    if channel:
        if len(payload["articles"][0]["content"].encode()) > 1024 * 1024:
            raise ValueError("渠道稿正文过大。")
        validate_draft_media(payload)
    return payload


class WechatDraftPreparations:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def owned(db, account_id, preparation_id):
        setup(db)
        row = db.execute(
            "SELECT body FROM wechat_draft_preparation WHERE id=? AND account=?",
            (str(preparation_id), account_id),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "当前经营账号找不到该草稿准备记录。")
        return json.loads(row["body"])

    @staticmethod
    def review_record(db, preparation_id, body):
        row = db.execute("SELECT * FROM wechat_channel_review WHERE preparation=?",
                         (str(preparation_id),)).fetchone()
        return row if row and row["digest"] == body["draftContentSha256"] else None

    def current(self, account_id, preparation, *, action="draft_read"):
        binding, app_id = self.store.directory.wechat_draft_preparation_scope(
            account_id, preparation["generation"], action=action,
        )
        if (binding.subject, app_id) != (preparation["subject"], preparation["wechatAppId"]):
            raise HTTPException(409, "原草稿准备的目标绑定已变更。")
        approved = self.store.creatives.approved_package(
            account_id, preparation["workId"], preparation["versionId"], preparation["reviewId"],
        )
        try:
            channel = preparation.get("channel")
            preview = approved_html(approved, channel=bool(channel))
            if channel:
                from .wechat_channel_media import channel_assets

                assets = channel_assets(preview["content"], approved["files"])
                if any(channel[key] != assets[key] for key in ("coverSha256", "omissions")):
                    raise ValueError
            payload = payload_for(approved, preview, preparation["coverMediaId"], channel)
            if (preview["sha256"] != preparation["approvedHtmlSha256"]
                    or preparation["payload"] != payload
                    or draft_content_digest(payload["articles"]) != preparation["draftContentSha256"]):
                raise ValueError
        except (KeyError, UnicodeError, ValueError):
            raise HTTPException(409, "草稿准备内容与原审批不一致。") from None
        return binding, approved

    def validate_for_schedule(self, account_id, preparation, *, db=None, preparation_id=None):
        if preparation.get("channel") and (
            db is None or self.review_record(db, preparation_id, preparation) is None
        ):
            raise HTTPException(409, "渠道稿尚未完成明确复审。")
        return self.current(account_id, preparation, action="draft_create")

    @staticmethod
    def media_proof(preparation, approved):
        from .wechat_channel_media import channel_assets

        channel = preparation.get("channel")
        if not channel:
            raise HTTPException(409, "需先固定并复审公众号渠道稿的封面和图片映射。")
        preview = approved_html(approved, channel=True)
        assets = channel_assets(preview["content"], approved["files"])
        return {
            "cover": {"id": preparation["coverMediaId"], "sha256": assets["coverSha256"]},
            "images": [{"url": channel["images"][image["key"]], "sha256": image["sha256"]}
                       for image in assets["images"]],
        }

    def assets(self, account_id, work, version, review):
        from .wechat_channel_media import channel_assets

        approved = self.store.creatives.approved_package(account_id, str(work), str(version), str(review))
        try:
            return channel_assets(approved_html(approved, channel=True)["content"], approved["files"])
        except ValueError:
            raise HTTPException(422, "已审媒体无法建立渠道映射。") from None

    def channel_details(self, account_id, preparation_id):
        with self.store.db() as db:
            body = self.owned(db, account_id, preparation_id)
        self.current(account_id, body)
        channel = body.get("channel")
        if not channel:
            raise HTTPException(404, "草稿准备没有渠道稿。")
        return {"html": body["payload"]["articles"][0]["content"],
                "draftContentSha256": body["draftContentSha256"],
                **{k: channel[k] for k in ("images", "omissions", "coverSha256")}}

    def schedule_readiness(self, account_id, preparation_id):
        """Show current local execution conditions without sending or claiming work."""
        from .effect_recovery import target_write_barrier
        from .postgres_draft_handoff import HandoffPending
        from .wechat_draft_writer import DraftNotSent, validate_draft_media

        with self.store.db() as db:
            body = self.owned(db, account_id, preparation_id)
            active = db.execute(
                """SELECT id FROM entry WHERE account=?
                   AND state NOT IN ('superseded','withdrawn','missed')
                   AND json_extract(descriptor,'$.wechatDraftPreparationId')=?
                   ORDER BY rowid DESC LIMIT 1""",
                (account_id, str(preparation_id)),
            ).fetchone()
            view_state = {"scheduleId": active["id"] if active else None, "quotedFeeCents": None}
            try:
                binding, approved = self.validate_for_schedule(
                    account_id, body, db=db, preparation_id=preparation_id,
                )
                self.store.authority.require_new(account_id)
            except HTTPException as error:
                return {**view_state, "status": "blocked", "reason": str(error.detail)}
            if not self.store.draft_write_configured():
                return {**view_state, "status": "local_only", "reason": "当前可保存本地排期。服务尚未启用公众号草稿执行。"}
            fee = self.store.draft_quote
            view_state["quotedFeeCents"] = fee
            try:
                if target_write_barrier(db, binding.platform, account_id, binding.subject):
                    raise HTTPException(409, "同一绑定有待核查操作，请先查看原排期。")
                self.store.authority.require_settled_legacy(account_id, binding.platform)
                validate_draft_media(body["payload"])
                if getattr(self.store.draft_writer, "media_verifier", None) is not None:
                    self.media_proof(body, approved)
                self.store.budget(db, account_id, body["workId"], fee, fee)
            except HTTPException as error:
                return {**view_state, "status": "local_only", "reason": str(error.detail)}
            except DraftNotSent as error:
                return {**view_state, "status": "local_only", "reason": str(error)}
        if self.store.draft_handoff is not None:
            try:
                self.store.draft_handoff.check_ready()
            except HandoffPending:
                return {**view_state, "status": "local_only", "reason": "共享草稿账本暂不可用，可保存本地排期，恢复前不会提交。"}
        return {**view_state, "status": "configured", "reason": "本地执行条件当前可用。到期仍需核对素材、授权和费用。"}

    def check_media(self, account_id, preparation_id):
        from .wechat_draft_writer import DraftMediaNotSent, DraftNotSent

        with self.store.db() as db:
            body = self.owned(db, account_id, preparation_id)
        _, approved = self.current(account_id, body, action="draft_create")
        proof = self.media_proof(body, approved)
        checker = self.store.draft_media_checker
        if checker is None:
            raise HTTPException(503, "当前运行实例未配置公众号素材读取。")
        descriptor = {
            "mode": "live", "action": "draft", "platform": "wechat-oa", "accountId": account_id,
            **{field: body[field] for field in ("generation", "subject", "wechatAppId", "draftContentSha256")},
        }
        try:
            checker(descriptor, body["payload"], proof)
        except DraftMediaNotSent as error:
            reasons = {
                "cover": "封面未能和该公众号下的已审原件匹配，请核对封面素材 ID。",
                "image": "正文图片字节未能和已审原件匹配，请核对渠道映射。",
                "scope": "素材核验期间无法确认原渠道授权，请刷新并检查绑定。",
            }
            return {"status": "blocked", "reason": reasons[error.component],
                    "component": error.component,
                    **({"imageIndex": error.image_index} if error.image_index is not None else {})}
        except DraftNotSent:
            return {"status": "blocked", "component": "scope",
                    "reason": "无法读取公众号素材，请检查原绑定授权、凭据和渠道连接。"}
        self.current(account_id, body, action="draft_create")
        return {"status": "verified", "imageCount": len(proof["images"]),
                "reason": "封面和正文图片已与已审文件匹配。本次核验未创建草稿。"}

    def review_channel(self, account_id, preparation_id, request):
        reviewer = request.reviewer.strip()
        if not reviewer:
            raise HTTPException(422, "请填写渠道稿复审人。")
        with running_writer(self.store.directory.root), self.store.db() as db:
            body = self.owned(db, account_id, preparation_id)
            if not body.get("channel") or request.draftContentSha256 != body["draftContentSha256"]:
                raise HTTPException(409, "渠道稿摘要已变更，请重新打开复审。")
            if not request.mediaAttested:
                raise HTTPException(422, "请确认已核对正文图片、封面素材 ID 和最终 HTML。")
            if body["channel"]["omissions"] and not request.omissionsAccepted:
                raise HTTPException(422, "请确认接受渠道稿的媒体移除。")
            self.current(account_id, body)
            previous = self.review_record(db, preparation_id, body)
            if previous and previous["reviewer"] != reviewer:
                raise HTTPException(409, "该渠道稿已有独立复审记录。")
            db.execute("INSERT OR IGNORE INTO wechat_channel_review VALUES(?,?,?,?)",
                       (str(preparation_id), request.draftContentSha256, reviewer,
                        datetime.now(timezone.utc).isoformat()))
            if self.review_record(db, preparation_id, body) is None:
                raise HTTPException(409, "渠道稿复审记录与当前摘要不一致。")
            return view(str(preparation_id), body, review=True)

    def prepare(self, account_id, request):
        root = self.store.directory.root
        work, version, review = map(str, (request.workId, request.versionId, request.reviewId))
        with running_writer(root):
            binding, app_id = self.store.directory.wechat_draft_preparation_scope(account_id, request.generation)
            approved = self.store.creatives.approved_package(account_id, work, version, review)
            channel = None
            channel_requested = request.channelMediaUrls is not None
            preview = approved_html(approved, channel=channel_requested)
            try:
                if channel_requested:
                    from .wechat_channel_media import channel_assets

                    assets = channel_assets(preview["content"], approved["files"])
                    channel = {
                        "images": request.channelMediaUrls, "omitAv": request.omitAv,
                        "omissions": assets["omissions"], "coverSha256": assets["coverSha256"],
                    }
                payload = payload_for(approved, preview, request.coverMediaId, channel)
                content_digest = draft_content_digest(payload["articles"])
            except (UnicodeError, ValueError):
                raise HTTPException(422, "已审作品的草稿内容无法核对。") from None
            body = {
                "workId": work, "versionId": version, "reviewId": review,
                "generation": request.generation, "subject": binding.subject, "wechatAppId": app_id,
                "coverMediaId": request.coverMediaId, "draftContentSha256": content_digest,
                "approvedHtmlSha256": preview["sha256"], "payload": payload,
                **({"channel": channel} if channel else {}),
            }
            packed = canonical(body)
            digest = sha256(packed.encode()).hexdigest()
            key = str(uuid5(NAMESPACE_URL, f"wechat-draft-preparation:{account_id}:{digest}"))
            with self.store.db() as db:
                setup(db)
                prior = db.execute(
                    "SELECT preparation FROM wechat_draft_preparation_intent WHERE account=? AND intent=?",
                    (account_id, str(request.intentId)),
                ).fetchone()
                if prior and prior["preparation"] != key:
                    raise HTTPException(409, "同一草稿准备意图已用于其他内容。")
                db.execute("INSERT OR IGNORE INTO wechat_draft_preparation VALUES(?,?,?,?)",
                           (key, account_id, work, packed))
                db.execute("INSERT OR IGNORE INTO wechat_draft_preparation_intent VALUES(?,?,?)",
                           (account_id, str(request.intentId), key))
                review_record = self.review_record(db, key, body) if channel else None
        return view(key, body, review=review_record)

    def listing(self, account_id, work_id):
        with self.store.creatives.runs.db() as db:
            self.store.creatives.runs.owner(db, account_id, str(work_id))
        with self.store.db() as db:
            setup(db)
            rows = db.execute(
                """SELECT p.id,p.body,r.digest AS reviewed FROM wechat_draft_preparation p
                   LEFT JOIN wechat_channel_review r ON r.preparation=p.id WHERE p.account=? AND p.work=?
                   ORDER BY p.rowid DESC LIMIT 30""", (account_id, str(work_id)),
            ).fetchall()
        if not rows:
            return {"items": []}
        approved = {(v["versionId"], v["reviewId"]) for v in self.store.catalog(account_id)
                    if v["workId"] == str(work_id)}
        account = self.store.directory.get(account_id)
        try:
            binding, app_id = self.store.directory.wechat_draft_preparation_scope(
                account_id, account["bindingGeneration"],
            )
            current_scope = (binding.generation, binding.subject, app_id)
        except HTTPException:
            current_scope = None
        current_previews = {}
        if current_scope is not None:
            for version, review in approved:
                try:
                    package = self.store.creatives.approved_package(account_id, str(work_id), version, review)
                    current_previews[version, review] = approved_html(package, channel=True)["sha256"]
                except HTTPException:
                    pass
        items = []
        for row in rows:
            body = json.loads(row["body"])
            version_review = body["versionId"], body["reviewId"]
            problem = ""
            if (body["generation"], body["subject"], body["wechatAppId"]) != current_scope:
                problem = "目标绑定或授权已变更，请为当前账号重新准备。"
            elif version_review not in approved:
                problem = "作品版本或审批已变更，请使用当前已审版本。"
            elif current_previews.get(version_review) != body["approvedHtmlSha256"]:
                problem = "原素材权利或已审预览无法核对，请检查当前作品。"
            items.append(view(row["id"], body, problem, row["reviewed"] == body["draftContentSha256"]))
        return {"items": items}
