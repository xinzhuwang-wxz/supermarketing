"""Manuscript endpoints reuse manual calendar entries, packages and publication receipts."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import zipfile
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from easel.manuscript_drafts import (
    Content, InvalidContent, Original, Variant,
    ImageEvidence as ImageEvidence, VisualReview as VisualReview,
)
from easel.manual_publish import PLATFORMS, resolve_media, validate_work_link
from web.output_access import require_export_media, selected_owner, variant_generation
from easel.recovery import digest
from easel.manuscript_channels import CHANNEL_FORMATS, DEFAULT_FORMAT, LEGACY_CHANNELS
from easel.manuscript_edits import has_open_conflict
from easel.manuscript_projection import calendar_view, ops_owner, original_scope
from easel.operating_accounts_api import selected_account, sessions
from easel.manuscripts import (
    Conflict,
    Manuscripts as Manuscripts,
    Missing,
    save_variant,
    variant_by_id,
)
from web.manuscript_extensions import (
    content_changed,
    installed,
    missing_cover,
    project_items,
    require_source,
)
from web.source_accounts import require_publish_allowed
from web import manuscript_generation as generation


class ImageSet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    media: list[str] = Field(min_length=1, max_length=32)
    hasCover: StrictBool = True


def article_layout(item: dict, fields: dict):
    from easel.manuscript_assessment import InvalidLayout, article_layout as layout
    try:
        return layout(item, fields, missing_cover=missing_cover)
    except InvalidLayout as exc:
        raise HTTPException(422, str(exc)) from exc


class Transition(BaseModel):
    generationReview: generation.GenerationReview | None = None
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    calendarStamp: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    confirmed: StrictBool = False
    date: str = Field(default="", pattern=r"^\d{4}-\d{2}-\d{2}$|^$")
    time: str = Field(default="", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$|^$")
    url: str = Field(default="", max_length=4096)


class WeChatDraftTransition(Transition):
    priorDraftId: str | None = Field(default=None, pattern=r"^[0-9A-Za-z_-]{1,128}$")
    expectedAccountFingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class WeChatFinalization(Transition):
    accountId: uuid.UUID
    bindingGeneration: Annotated[StrictInt, Field(ge=1)]


class TargetAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: Annotated[StrictInt, Field(ge=1)]
    accountId: str = Field(max_length=36)
    bindingGeneration: Annotated[StrictInt, Field(ge=0)] | None = None
    confirmed: StrictBool = False


def manuscript_drafts(web):
    """Bind the host's live storage barrier and generation policy to shared draft intake."""
    from easel.manuscript_policy import writer

    return writer(
        web.OPERATING_ACCOUNTS, web.OUTPUTS_DIR, project=generation.ROOT,
        check_outputs=lambda: web._require_restored_outputs(), assess=generation.assess, reset=generation.reset,
    )


class ManuscriptAPI:
    """Bind handlers to the running app and its current account and output directories."""

    def __init__(self, web):
        self.web = web

    @contextmanager
    def _store(self):
        try:
            yield manuscript_drafts(self.web).store()
        except Missing as error:
            raise HTTPException(404, str(error)) from error
        except Conflict as error:
            raise HTTPException(409, str(error)) from error
        except OSError as error:
            raise HTTPException(503, "稿件库暂时无法读写，请检查存储与权限") from error

    def _account(self, platform: str, account: str):
        try:
            identifier = uuid.UUID(account) if account else None
        except ValueError as error:
            raise HTTPException(422, "经营账号编号无效") from error
        return self.web._manual_publish_account(platform, identifier)

    def _target(self, account: dict) -> dict | None:
        key, generation = account["accountId"], account["bindingGeneration"]
        if not account["bound"] or account["platform"] not in PLATFORMS:
            return None
        authorization = self.web.OPERATING_ACCOUNTS.binding_status(key, generation, external=True)
        actions = authorization["actions"]
        if authorization["state"] != "authentication" or "identity" not in actions:
            return None
        require_publish_allowed(self.web.OPERATING_ACCOUNTS, key)
        return {
            "accountId": key,
            "platform": account["platform"],
            "displayName": account["displayName"],
            "subject": account["subject"],
            "bindingGeneration": generation,
            "browserDraft": account["platform"] == "wechat-oa" and "browser_draft" in actions,
            "draftPreparation": account["platform"] == "wechat-oa" and {"draft_read", "draft_create"}.issubset(actions),
        }

    def publish_targets(self, response: Response):
        response.headers["Cache-Control"] = "no-store"
        choices = []
        for account in self.web.OPERATING_ACCOUNTS.list_accounts():
            try:
                choice = self._target(account)
            except HTTPException as error:
                if error.status_code not in (403, 404, 409):
                    raise
                continue
            if choice:
                choices.append(choice)
        return {"accounts": choices}

    def _require_target(self, platform: str, account: str, generation: int | None):
        account = self._account(platform, account)
        choice = self._target(self.web.OPERATING_ACCOUNTS.get(account))
        if not choice or (generation is not None and generation != choice["bindingGeneration"]):
            raise Conflict("发布账号的绑定不可用或已变更，请刷新后再选")
        return choice

    def _action_account(self, variant: dict):
        account = variant["accountId"]
        if account and variant.get("publishTargetChosen") and not variant.get("manualOnly"):
            target = self._require_target(
                variant["platform"], account, variant["publishTargetGeneration"]
            )
            return target["accountId"]
        return self._account(variant["platform"], account)

    _ops_owner = staticmethod(ops_owner)
    _original_scope = staticmethod(original_scope)

    def _require_owner(self, item, request, *, history=False):
        owner = self._original_scope(item)
        if not owner:
            return
        account = owner["accountId"]
        if not isinstance(account, str):
            raise HTTPException(409, "原稿账号记录无效，请核对原件")
        if history and self._ops_owner(item):
            if request is not None and selected_account(self.web.OPERATING_ACCOUNTS, request) != account:
                raise HTTPException(403, "请切换到托管稿件所属的经营账号")
            return
        platform = owner.get("platform") or self.web.OPERATING_ACCOUNTS.get(account)["platform"]
        self._editorial_account(platform, account, owner.get("bindingGeneration", 0), request)

    @staticmethod
    def _variant_creator(variant):
        contract = variant.get("generationContract") or {}
        if generation.configured(contract) or "editorialGeneration" in variant:
            return contract.get("accountId") or variant.get("accountId")
        if variant.get("sharedTargetOnly"):
            return None
        return variant.get("creationAccountId") or (
            variant.get("accountId") if not variant.get("publishTargetChosen") else None
        )

    def _require_variant_owner(self, item, variant, request):
        """Keep a shared original readable without exposing a different creator's draft."""
        self._require_owner(item, request)
        creator = self._variant_creator(variant)
        if not creator:
            return
        contract = variant.get("generationContract") or {}
        if variant.get("accountId") != creator or contract.get("accountId", creator) != creator:
            raise Conflict("稿件创作账号与原记录不一致")
        bound = variant_generation(variant)
        self._editorial_account(variant["platform"], creator, 0 if bound is None else bound, request)

    def visible(self, items, request):
        """Filter before exposing titles, source materials or individual platform revisions."""
        if request is None:
            return items
        result = []
        for item in items:
            try:
                self._require_owner(item, request, history=True)
            except (Conflict, HTTPException):
                continue
            versions = []
            for variant in item["variants"]:
                try:
                    self._require_variant_owner(item, variant, request)
                except (Conflict, HTTPException):
                    continue
                versions.append(variant)
            result.append({**item, "variants": versions})
        return result

    def _require_session(self, account, handle):
        with self.web.OPERATING_ACCOUNTS.db() as db:
            sessions(db)
            if not db.execute("SELECT 1 FROM account_session WHERE handle=? AND account_id=?",
                              (handle, account)).fetchone():
                raise HTTPException(403, "经营账号已切换，请重新授权")

    def _editorial_account(self, platform, account, generation, request):
        if account and request is not None and selected_account(self.web.OPERATING_ACCOUNTS, request) != account:
            raise HTTPException(403, "请切换到稿件所属的经营账号")
        manuscript_drafts(self.web).require_account(platform,account,generation)

    def _require_open(self, item, variant):
        if item.get("latestId", item["id"]) != item["id"]:
            raise Conflict("历史稿件保留原始记录，请打开最新版本")
        if variant["requestOnly"]:
            raise Conflict("请先完成平台改写")
        if variant["status"] == "published":
            raise Conflict("已发布版本保留原始记录，请另存新版本")
        if variant["scheduleId"]:
            rows = self.web._read_schedule()
            row = next((r for r in rows if r.get("id") == variant["scheduleId"]), None)
            if self._calendar_view(variant, row)["status"] == "published":
                raise Conflict("此版本已在日历回填发布，请另存新版本")

    def _guard_variant(self, item, variant, request):
        self._require_variant_owner(item, variant, request)
        if not variant["requestOnly"]:
            self._require_open(item, variant)

    def choose_target(self, key: str, variant_id: str, req: TargetAccount, request: Request = None):
        if not req.confirmed:
            raise HTTPException(422, "请确认发布目标")
        with self._store() as store, store.edit(key) as item:
            variant = variant_by_id(item, variant_id, req.revision)
            if variant["requestOnly"]:
                raise Conflict("请先完成平台改写，再选择发布目标")
            self._guard_variant(item, variant, request)
            creative = variant.get("creationAccountId") or (variant["accountId"] if
                "editorialGeneration" in variant or generation.configured(variant.get("generationContract")) else "")
            if creative and req.accountId and creative != req.accountId:
                raise Conflict("当前版本保留创作账号，请另建目标账号的版本")
            target = self._require_target(
                variant["platform"], req.accountId, req.bindingGeneration
            ) if req.accountId else None
            account_id = target["accountId"] if target else creative
            next_generation = target["bindingGeneration"] if target else None
            settings = {
                "accountId": account_id,
                "publishTargetChosen": True,
                "publishTargetGeneration": next_generation,
                "manualOnly": not bool(target) and bool(creative),
            }
            if any(variant.get(field) != value for field, value in settings.items()):
                prior = variant.get("generationContract")
                snapshot = prior
                if (not prior or prior["accountId"] != account_id
                        or target and prior["bindingGeneration"] != settings["publishTargetGeneration"]):
                    snapshot = generation.freeze(self.web.OPERATING_ACCOUNTS, variant["platform"], account_id,
                        skill=variant["skill"] if variant.get("mode") == "skill" else "", outputs=self.web.OUTPUTS_DIR)
                if snapshot is not prior or generation.needs_intake_revision(item, variant):
                    snapshot = generation.intake_source(self.web.OPERATING_ACCOUNTS, item, variant["platform"],
                                                        variant["format"], account_id, snapshot)
                if generation.configured(snapshot) and not generation.visible(self.web.OPERATING_ACCOUNTS, snapshot, request):
                    raise HTTPException(403, "请先选中目标经营账号再核对账号包")
                invalidate = snapshot != prior and (generation.configured(prior) or generation.configured(snapshot))
                self._retire_schedule(variant)
                variant.update(
                    settings, ownerEpoch=variant.get("ownerEpoch", 0) + 1,
                    packagePath="", scheduleId="", scheduleRevision="", date="", time="",
                    status="draft" if invalidate or variant["status"] == "draft" else "reviewed",
                    revision=variant["revision"] + 1,
                    updatedAt=datetime.now(timezone.utc).isoformat(),
                )
                if invalidate:
                    variant["reviewedAt"] = ""
                    content_changed(variant)
                if snapshot != prior:
                    variant["generationContract"] = snapshot
                    generation.reset(item, variant, self.web.OUTPUTS_DIR)
        return {**self._view([item], request)[0], "changedVariantId": variant_id}

    def rebind_draft_targets(self, account_id: str, binding_generation: int, request: Request = None):
        """Move editable WeChat drafts to a verified rebinding; preserve protected versions."""
        updated = []
        skipped = []
        with self._store() as store:
            candidates = [
                (item["id"], variant["id"], variant["revision"], variant["status"], bool(variant["requestOnly"]),
                 generation.configured(variant.get("generationContract")))
                for item in store.list()
                for variant in item["variants"]
                if variant["platform"] == "wechat-oa"
                and variant.get("publishTargetChosen")
                and variant.get("accountId") == account_id
                and variant.get("publishTargetGeneration") != binding_generation
            ]
        for manuscript_id, variant_id, revision, status, request_only, protected_contract in candidates:
            if status not in {"draft", "reviewed"} or request_only or (status == "reviewed" and protected_contract):
                skipped.append({"manuscriptId": manuscript_id, "variantId": variant_id, "status": status})
                continue
            result = self.choose_target(manuscript_id, variant_id, TargetAccount(
                revision=revision,
                accountId=account_id,
                bindingGeneration=binding_generation,
                confirmed=True,
            ), request)
            variant = next(row for row in result["variants"] if row["id"] == variant_id)
            updated.append({
                "manuscriptId": manuscript_id,
                "variantId": variant_id,
                "revision": variant["revision"],
                "bindingGeneration": variant["publishTargetGeneration"],
            })
        return {"updated": updated, "skipped": skipped}

    def download_body(self, key: str, variant_id: str, revision: int, request: Request):
        """Read the precise saved UTF-8 document used by generation checks."""
        with self._store() as store:
            item = store.get(key)
            self._require_owner(item, request)
            row = next((v for v in item["variants"] if v["id"] == variant_id), None)
            if not row:
                raise Missing("平台稿件不存在")
            accounts = self.web.OPERATING_ACCOUNTS
            if row.get("accountId") and selected_account(accounts, request) != row["accountId"]:
                raise HTTPException(403, "请切换到平台稿所属账号")
            if "editorialGeneration" in row:
                self._editorial_account(row["platform"], row["accountId"], row["editorialGeneration"], request)
            if not generation.visible(accounts, row.get("generationContract") or {}, request):
                raise HTTPException(403, "请核对原稿件账号和绑定代次")
            document = generation.stored_document(item, row)
            if not document or revision != row["revision"]:
                raise Conflict("稿件版本已变或尚未保存，请先核对当前版本")
            return Response(document["content"], media_type="text/markdown; charset=utf-8",
                            headers={"Content-Disposition": 'attachment; filename="body.md"',
                                     "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    def generation_check(self, key: str, variant_id: str, req: generation.GenerationCheck, request: Request):
        with self._store() as store, store.media_lock(), store.edit(key) as item:
            self._require_owner(item, request)
            require_source(item)
            variant = variant_by_id(item, variant_id, req.revision)
            self._guard_variant(item, variant, request)
            return generation.check(self, item, variant, request, req.generationReview)

    def _content(self, req: Content) -> dict:
        try:
            return manuscript_drafts(self.web).normalize(req)
        except InvalidContent as exc:
            raise HTTPException(422, str(exc)) from exc

    _calendar_view = staticmethod(calendar_view)

    def _view(self, items: list[dict], request: Request = None, *, listing=False) -> list[dict]:
        directory = self.web.OPERATING_ACCOUNTS
        if request is not None:
            if not listing:
                for item in items:
                    self._require_owner(item, request, history=True)
            items = self.visible(items, request)
        items = [generation.project(generation.project_intake(self.web, item, request), directory, request)
                 for item in project_items(items)]
        for item in items:
            item["variants"] = [generation.project(row, directory, request) for row in item["variants"]]
            item.pop("variantEdits", None)
            item.pop("adaptationReceipts", None)
            for version in item["variants"]:
                version.pop("sharedTargetOnly",None)
        if not any(v["scheduleId"] for item in items for v in item["variants"]):
            return items
        rows = {row["id"]: row for row in self.web._read_schedule() if "id" in row}
        for item in items:
            item["variants"] = [
                self._calendar_view(variant, rows.get(variant["scheduleId"]))
                for variant in item["variants"]
            ]
        return items

    def list_manuscripts(self, request: Request = None):
        with self._store() as store:
            return {"items": self._view(store.list(), request, listing=True)}

    def get_manuscript(self, key: str, request: Request = None):
        with self._store() as store:
            item = store.get(key)
            self._require_owner(item, request, history=True)
            return self._view([item], request)[0]

    async def classify(self, key: str, request: Request = None):
        """Fill server-generated editorial metadata without editing any platform version."""
        from web.manuscript_adapt import generate_editorial_labels

        with self._store() as store:
            item = store.get(key)
            self._require_owner(item, request)
        existing = item["metadata"].get("editorialLabels")
        if existing:
            return {"labels": existing, "created": False}
        labels = await generate_editorial_labels(item["title"], item["body"])
        with self._store() as store, store.edit(key) as current:
            self._require_owner(current, request)
            existing = current["metadata"].get("editorialLabels")
            if existing:
                return {"labels": existing, "created": False}
            current["metadata"]["editorialLabels"] = labels
        return {"labels": labels, "created": True}

    def download_images(self, key: str, request: Request = None):
        """Stream only the immutable original images, in source order, without an approval effect."""
        with self._store() as store:
            item = store.get(key)
            self._require_owner(item, request)
            require_export_media(self.web, request, item["media"])
            files = resolve_media(self.web.OUTPUTS_DIR.resolve(), item["media"])
            if not files or any(
                path.suffix.lower() not in self.web.IMAGE_EXTS for path in files
            ):
                raise HTTPException(422, "本稿无可打包的原始图集")
            if [digest(path) for path in files] != item.get("mediaHashes"):
                raise Conflict("原图已变化，请核对来源包")
            credits = item["metadata"].get("images") or []
            has_cover = (
                isinstance(credits, list)
                and bool(credits)
                and isinstance(credits[0], dict)
                and credits[0].get("role") == "cover"
            )
            return self._zip_images(key, files, has_cover)

    def download_current_images(self, key: str, req: ImageSet, request: Request = None):
        """Download the editor's current selection, without saving or reviewing a draft."""
        with self._store() as store:
            self._require_owner(store.get(key), request)
            try:
                files = resolve_media(self.web.OUTPUTS_DIR.resolve(), req.media)
            except (ValueError, OSError) as error:
                raise HTTPException(422, "图片已不可用，请核对当前素材") from error
            require_export_media(self.web, request, req.media)
            if any(path.suffix.lower() not in self.web.IMAGE_EXTS for path in files):
                raise HTTPException(422, "只支持下载图片")
            return self._zip_images(key, files, req.hasCover)

    @staticmethod
    def _zip_images(key, files, has_cover):
        package = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
        try:
            with zipfile.ZipFile(package, "w") as archive:
                for i, path in enumerate(files):
                    name = (
                        "封面"
                        if has_cover and i == 0
                        else f"正文-{i + 1 - int(has_cover):02d}"
                    )
                    archive.write(path, name + path.suffix.lower())
            package.seek(0)
        except Exception:
            package.close()
            raise
        return StreamingResponse(
            iter(lambda: package.read(128 * 1024), b""),
            media_type="application/zip",
            background=BackgroundTask(package.close),
            headers={
                "Content-Disposition": f'attachment; filename="images-{key}.zip"',
                "Cache-Control": "no-store",
            },
        )

    def create_manuscript(self, req: Original, request: Request = None):
        if req.source == "ops":
            raise HTTPException(422, "请从账号运营生成托管稿件")
        if req.source == "选题库":
            raise HTTPException(422, "请从对应选题创建平台待审稿")
        with self._store() as store, store.media_lock():
            if len(json.dumps(req.metadata, ensure_ascii=False).encode()) > 1024 * 1024:
                raise HTTPException(413, "来源信息不能超过 1 MB")
            from easel.manuscript_adaptations import generation_input

            original = self._content(req)
            account = req.metadata.get("accountId") or ""
            if account and (not isinstance(account,str) or request is None or
                    selected_account(self.web.OPERATING_ACCOUNTS,request)!=account):
                raise HTTPException(403,"请切换到原稿所属经营账号")
            platform = req.metadata.get("platform") or ""
            private_owner = None
            if original["media"]:
                private_owner = require_export_media(
                    self.web, request, original["media"], package_account=account or None
                )
            if private_owner:
                # Older importers omit account fields. Only verified media receipts can supply an owner.
                scope = selected_owner(self.web, request)
                if scope.get("accountId") != private_owner:
                    raise HTTPException(403, "请选中原件所属账号再保存原稿")
                pinned = req.metadata.get("bindingGeneration")
                if (platform and platform != scope["platform"]) or (
                    pinned is not None and (type(pinned) is not int or pinned != scope["bindingGeneration"])
                ):
                    raise Conflict("原稿与素材的平台或账号绑定代次不一致")
                account, platform = private_owner, scope["platform"]
                original["metadata"] = {**req.metadata, **scope}
                req = req.model_copy(update={"metadata": original["metadata"]})
            if not isinstance(platform, str):
                raise HTTPException(422, "请核对原稿平台")
            fmt = req.metadata.get("format")
            if fmt not in CHANNEL_FORMATS.get(platform, ("article", "image", "text", "video")):
                fmt = DEFAULT_FORMAT.get(platform, "article")
            profile = generation.intake_profile(original, platform, fmt)
            if profile:
                platform = profile["platform"]
            if req.sourceGenerationId or (account and platform) or profile:
                if not isinstance(account, str) or platform not in PLATFORMS:
                    raise HTTPException(422, "请核对原稿平台和经营账号")
                snapshot = generation_input(self.web.OPERATING_ACCOUNTS, req.sourceGenerationId, None, req) if req.sourceGenerationId else None
                manuscript_drafts(self.web).prepare(original, platform, account, snapshot=snapshot, profile=profile, fmt=fmt)
            if account and req.metadata.get("bindingGeneration") is not None:
                self._editorial_account(platform, account, req.metadata["bindingGeneration"], request)
            self._require_owner(original, request)
            saved = store.create(original)
            if private_owner and self._original_scope(saved).get("accountId") != private_owner:
                raise Conflict("已有同一来源版本的稿件，无法变更其归属，请另存新版本")
            return self._view([saved], request)[0]

    def put_variant(self, key: str, req: Variant, request: Request = None):
        if req.platform not in LEGACY_CHANNELS and req.format not in CHANNEL_FORMATS[req.platform]:
            raise HTTPException(422, "当前平台不支持此稿件格式")
        if req.format == "text" and req.media:
            raise HTTPException(422, "文字稿不含附件，请移除素材或切换为图文")
        if req.format == "image" and any(
            Path(p).suffix.lower() in self.web.VIDEO_EXTS for p in req.media
        ):
            raise HTTPException(422, "图文稿仅支持图片")
        if bool(req.id) != bool(req.revision):
            raise HTTPException(422, "修改平台稿件需要同时提供编号和版本号")
        with self._store() as store, store.media_lock(), store.edit(key) as item:
            self._require_owner(item, request)
            owner = self._ops_owner(item)
            if owner:
                if req.platform != owner.get("platform") or (req.accountId and req.accountId != owner["accountId"]):
                    raise Conflict("托管原稿保留原经营账号和平台")
                if not req.accountId:
                    req = req.model_copy(update={"accountId": owner["accountId"]})
            if not req.accountId and not req.id:
                active = generation.creation_account(self.web.OPERATING_ACCOUNTS, request, item, req.platform)
                if active:
                    req = req.model_copy(update={"accountId": active})
            owner_account = self._original_scope(item).get("accountId")
            if owner_account and req.accountId and owner_account != req.accountId:
                raise Conflict("本稿仅限原所属账号制作")
            active = selected_account(self.web.OPERATING_ACCOUNTS, request) if request is not None else None
            if req.accountId and active and active != req.accountId:
                raise HTTPException(403, "请切换到稿件所属经营账号")
            if req.adaptOperationId:
                from easel.manuscript_adaptations import adoption

                original = adoption(self.web.OPERATING_ACCOUNTS, req.adaptOperationId, item, req)
                if original:
                    self._require_variant_owner(item, original, request)
                    return {**self._view([item], request)[0], "changedVariantId": original["id"]}
            fields = self._content(req)
            if req.adaptOperationId and any(
                path not in item["media"] or item["mediaHashes"][item["media"].index(path)] != signature
                for path, signature in zip(fields["media"], fields["mediaHashes"])
            ):
                raise Conflict("改写来源素材已变化，请核对原稿")
            if owner:
                fields["editorialGeneration"] = owner.get("bindingGeneration", 0)
            receipt = item.get("creationReceipt", {})
            if receipt.get("ideaId"):
                if req.accountId != receipt["accountId"] or (req.accountId and req.platform != receipt["platform"]):
                    raise Conflict("此原稿保留选题归属，请从选题创建目标账号的稿件")
                fields["editorialGeneration"] = receipt["bindingGeneration"]
            previous = (
                variant_by_id(item, req.id, req.revision).copy() if req.id else None
            )
            if previous:
                self._guard_variant(item, previous, request)
                if previous.get("creationAccountId") and req.accountId != previous["creationAccountId"]:
                    raise Conflict("此版本已绑定创作账号，请另建其他账号的版本")
                if previous["platform"] != req.platform or previous["accountId"] != req.accountId:
                    if "editorialGeneration" in previous:
                        raise Conflict("选题稿件保留原平台和账号，请新建其他版本")
                    fields["ownerEpoch"] = previous.get("ownerEpoch", 0) + 1
            if previous and req.platform == "wechat-oa" and req.format == "article":
                if "coverMissing" not in req.model_fields_set:
                    fields["coverMissing"] = previous.get("coverMissing")
                inline = (
                    fields["media"]
                    if missing_cover(item, fields)
                    else fields["media"][1:]
                )
                for name in ("placements", "captions"):
                    if name not in req.model_fields_set and previous.get(name):
                        fields[name] = {
                            p: v for p, v in previous[name].items() if p in inline
                        }
            generation.retain_image_evidence(item, previous, fields)
            positions, captions = article_layout(item, fields)
            fields["accountId"] = self._account(req.platform, req.accountId)
            fields["placements"] = positions or None
            fields["captions"] = fields["captions"] or None
            fields["coverMissing"] = fields["coverMissing"] or None
            # A legacy article can carry implicit source positions and captions.
            # Sending these values explicitly is not a change to approved copy.
            if positions is not None:
                for saved in [previous] if previous else item["variants"]:
                    if saved["status"] == "published" or any(
                        saved.get(k) != v
                        for k, v in fields.items()
                        if k not in {"id", "revision", "placements", "captions"}
                    ):
                        continue
                    if article_layout(item, saved) == (positions, captions):
                        fields["placements"] = saved.get("placements")
                        fields["captions"] = saved.get("captions")
                        break
            else:
                for name in ("placements", "captions", "coverMissing"):
                    if not (previous and previous.get(name)):
                        fields.pop(name)
            if previous and previous.get("publishTargetChosen") and (
                fields["accountId"] != previous["accountId"]
                or fields["platform"] != previous["platform"]
            ):
                fields.update(publishTargetChosen=False, publishTargetGeneration=None, manualOnly=False)
            if req.accountId and (not previous or not previous.get("accountId")):
                fields["creationAccountId"] = req.accountId
            if previous and "visualReview" not in fields and previous.get("visualReview") and any(
                previous.get(key) != fields.get(key) for key in ("mediaHashes", "media", "placements", "coverMissing")
            ):
                fields["visualReview"] = None
            snapshot = generation.for_save(self.web, item, previous, req)
            if snapshot:
                if generation.configured(snapshot) and not generation.visible(self.web.OPERATING_ACCOUNTS, snapshot, request):
                    raise HTTPException(403, "请切换到稿件所属账号并核对绑定代次")
                fields["generationContract"] = snapshot
            if fields["media"]:
                require_export_media(self.web,request,fields["media"],package_account=req.accountId or owner_account or "")
            if (not previous and not active and not owner_account and req.accountId and
                    not generation.configured(snapshot)):
                # Legacy guest imports can name a publishing destination without reading its private context.
                fields["sharedTargetOnly"] = True
            variant = save_variant(item, fields)
            if snapshot and ((previous and previous["revision"] != variant["revision"]) or not variant.get("generationReport")):
                generation.reset(item, variant, self.web.OUTPUTS_DIR)
            if req.adaptOperationId:
                item["adaptationReceipts"][req.adaptOperationId] = variant["id"]
            if previous and previous["revision"] != variant["revision"]:
                content_changed(variant)
                self._retire_schedule(previous)
        return {**self._view([item], request)[0], "changedVariantId": variant["id"]}

    @staticmethod
    def _draft_id(record: dict) -> str:
        receipt = record.get("receipt", {})
        draft_id = receipt.get("media_id")
        if (
            record["state"] in {"success", "remote_succeeded"}
            and receipt.get("draft") is True
            and isinstance(draft_id, str)
            and re.fullmatch(r"[0-9A-Za-z_-]{1,128}", draft_id)
        ):
            return draft_id
        return ""

    def _wechat_intent(self, item: dict, variant: dict, fingerprint: str):
        """Separate editorial revision numbers from the snapshot actually sent to WeChat."""
        positions, captions = article_layout(item, variant)
        summary = variant.get("summary", item.get("metadata", {}).get("summary", "")) or ""
        if not isinstance(summary, str) or len(summary) > 120 or "\x00" in summary:
            raise HTTPException(422, "公众号分享摘要最多 120 字，请修订摘要并重新核对")
        payload = self.web.PublishRequest(
            wechatSummary=summary or None,
            title=variant["title"], body=variant["body"], tags=variant["tags"],
            media=variant["media"], placements=positions, captions=captions, draft=True,
            wechatAccountFingerprint=fingerprint or None,
        )
        if variant.get("accountId") and variant.get("publishTargetChosen"):
            payload.accountId = variant["accountId"]
            payload.bindingGeneration = variant["publishTargetGeneration"]
        snapshot = payload.model_dump(exclude={"idempotencyKey"})
        prefix = f"manuscript-draft-{variant['id']}-"
        encoded = json.dumps(
            [snapshot, variant.get("mediaHashes", [])], ensure_ascii=False, sort_keys=True
        ).encode()
        slot = prefix + "content-" + hashlib.sha256(encoded).hexdigest()[:32]
        same = None
        previous = ""
        previous_account = ""
        historical_ids = []
        unresolved = False
        try:
            history = self.web._publish_store().matching_intents("wechat-oa", prefix)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise HTTPException(503, "公众号草稿回执暂不可核对，请核查账本后重试。") from error
        for record in history:
            key = record["idempotency_key"]
            submitted = record["payload"]
            recorded_account = submitted.get("wechatAccountFingerprint") or ""
            if ((submitted.get("accountId"), submitted.get("bindingGeneration")) !=
                    (payload.accountId, payload.bindingGeneration)
                    or recorded_account and recorded_account != fingerprint
                    or payload.accountId and not recorded_account):
                # A different login's draft ID is neither a receipt for this
                # account nor authority to send a replacement on a new login.
                if record["state"] in {"unknown", "submitting", "remote_succeeded", "success"}:
                    unresolved = True
                continue
            matches = bool(fingerprint and recorded_account == fingerprint and key == slot)
            if matches and (same is None or (not self._draft_id(same) and self._draft_id(record))):
                same = record
            if not matches and (prior_id := self._draft_id(record)):
                if prior_id not in historical_ids:
                    historical_ids.append(prior_id)
                if not previous:
                    previous = prior_id
                    previous_account = (
                        "unverified" if not recorded_account or not fingerprint
                        else "current" if recorded_account == fingerprint
                        else "different"
                    )
            if (record["state"] in {"unknown", "submitting"}
                    and (not recorded_account or recorded_account == fingerprint)):
                unresolved = True
        # The original key already includes media hashes. Keep it stable for historical receipts.
        payload.mediaHashes = variant.get("mediaHashes", [])
        payload.idempotencyKey = same["idempotency_key"] if same else slot
        return payload, same, previous, previous_account, unresolved, historical_ids[:20]

    def wechat_draft_status(self, key: str, variant_id: str, revision: int, request: Request = None):
        """Show the saved receipt or flag a different remote draft without submitting."""
        with self._store() as store:
            item = store.get(key)
            self._require_owner(item, request)
            variant = next((v for v in item["variants"] if v["id"] == variant_id), None)
        if not variant or variant["revision"] != revision:
            raise HTTPException(404, "未找到该稿件版本")
        self._require_variant_owner(item, variant, request)
        if variant["platform"] != "wechat-oa" or variant["format"] != "article":
            return {"draftId": ""}
        if variant.get("manualOnly") or (variant.get("publishTargetChosen") and not variant.get("accountId")):
            return {"draftId": ""}
        if variant.get("accountId") and not variant.get("publishTargetChosen"):
            return {"draftId": "", "unavailableReason": "创作账号尚未确认为公众号草稿目标"}
        self.web._require_publication_actor(variant.get("accountId"), request)
        if variant.get("accountId"):
            try:
                fingerprint = self.web._named_wechat_draft_fingerprint(
                    variant["accountId"], variant["publishTargetGeneration"],
                )
            except HTTPException as error:
                return {"draftId": "", "unavailableReason": error.detail}
        else:
            fingerprint = self.web._mp_login_status().get("accountFingerprint") or ""
        _, current, previous, previous_account, unresolved, historical_ids = self._wechat_intent(item, variant, fingerprint)
        if current:
            self.web._authorize_publication(current, request)
        draft_id = self._draft_id(current) if current else ""
        result = {"draftId": draft_id, "accountFingerprint": fingerprint}
        if previous and not draft_id:
            result["priorDraftId"] = previous
            result["priorDraftAccount"] = previous_account
        if len(historical_ids) > 1:
            result["historicalDraftIds"] = historical_ids
        if unresolved and not draft_id:
            result["needsReconciliation"] = True
        return result

    async def wechat_draft(self, key: str, variant_id: str, req: WeChatDraftTransition, request: Request = None):
        if not req.confirmed:
            raise HTTPException(422, "请确认存入公众号草稿箱")
        self.web._require_automated_publishing(reviewed_wechat_draft=True)
        with self._store() as store:
            item = store.get(key)
            store.require_latest(item)
            require_source(item)
            variant = variant_by_id(item, variant_id, req.revision)
            self._guard_variant(item, variant, request)
            if (variant["platform"] != "wechat-oa" or variant["format"] != "article"
                or variant["status"] not in {"reviewed", "scheduled", "handed_off"}
                or variant.get("manualOnly") or variant["requestOnly"] or (variant.get("accountId") and not variant.get("publishTargetChosen"))
                or (variant.get("publishTargetChosen") and not variant.get("accountId"))):
                raise HTTPException(409, "请核对审核状态和发布目标。当前稿件不能使用此公众号草稿入口")
            if not variant["media"] or missing_cover(item, variant):
                raise HTTPException(422, "请添加封面后重新审核")
            current = self._content(Content(title=variant["title"], body=variant["body"], media=variant["media"]))
            if current["mediaHashes"] != variant["mediaHashes"]:
                raise Conflict("素材已变化，请保存并重新审核")
            named = bool(variant.get("accountId"))
            self.web._require_publication_actor(variant.get("accountId"), request)
            fingerprint = (
                self.web._named_wechat_draft_fingerprint(variant["accountId"], variant["publishTargetGeneration"])
                if named else self.web._mp_login_status().get("accountFingerprint") or ""
            )
            if not fingerprint or req.expectedAccountFingerprint != fingerprint:
                raise Conflict("公众号身份未核对或已切换，请先在账号页验证公众号后台登录，再核对草稿。")
            payload, previous, prior_id, _, unresolved, _ = self._wechat_intent(item, variant, fingerprint)
            if previous and previous["state"] != "prepared":
                self.web._authorize_publication(previous, request)
                return self.web._publish_view(previous)
            if previous is None:
                generation.check(self, item, variant, request, enforce=True)
            if unresolved:
                raise Conflict("此前的公众号草稿结果待核实，请先在公众号后台核对。")
            if prior_id and req.priorDraftId != prior_id:
                raise Conflict(f"已有旧版草稿 {prior_id}。请先核对旧稿，再确认新建当前版。")
        if named:
            return await self.web._submit_publication("wechat-oa", payload, request, named_wechat_draft=True)
        return await self.web._submit_publication("wechat-oa", payload, request)

    async def finalize_wechat(self, key: str, variant_id: str, req: WeChatFinalization, request: Request = None):
        if not req.confirmed:
            raise HTTPException(422, "请确认当前稿件定稿并存入公众号草稿箱")
        self.web._require_automated_publishing(reviewed_wechat_draft=True)
        with self._store() as store:
            item = store.get(key)
            store.require_latest(item)
            require_source(item)
            variant = variant_by_id(item, variant_id, req.revision)
            self._guard_variant(item, variant, request)
            if (
                variant["platform"] != "wechat-oa" or variant["format"] != "article"
                or variant["status"] != "draft" or variant["requestOnly"]
                or variant.get("manualOnly") or not variant.get("publishTargetChosen")
                or variant.get("accountId") != str(req.accountId)
                or variant.get("publishTargetGeneration") != req.bindingGeneration
            ):
                raise Conflict("稿件或公众号目标已变化，请刷新后重新确认")
            if len(variant["title"]) > 64 or not variant["title"].strip() or missing_cover(item, variant):
                raise HTTPException(422, "存入公众号草稿箱需要有效标题和封面")
        fingerprint = self.web._named_wechat_draft_fingerprint(str(req.accountId), req.bindingGeneration)
        previous = self.wechat_draft_status(key, variant_id, req.revision, request)
        if previous.get("accountFingerprint") != fingerprint or previous.get("needsReconciliation"):
            raise HTTPException(409, "此前的草稿结果或公众号身份待核对，请先检查公众号后台")
        reviewed = self.transition(key, variant_id, "review", req, request)
        version = next(v for v in reviewed["variants"] if v["id"] == variant_id)
        try:
            draft = await self.wechat_draft(key, variant_id, WeChatDraftTransition(
                confirmed=True, revision=version["revision"], expectedAccountFingerprint=fingerprint,
                priorDraftId=previous.get("priorDraftId"),
            ), request)
        except HTTPException as error:
            return {"item": reviewed, "draft": None, "message": str(error.detail)}
        return {"item": reviewed, "draft": draft, "message": draft.get("message", "")}

    def record_calendar_publication(
        self, key: str, variant_id: str, revision: int | None, day: str, published: bool, url: str | None = None, request: Request = None,
    ):
        from web.manuscript_calendar import CALENDAR_RECEIPT, studio_row, studio_variant

        with self._store() as store, store.edit(key) as item:
            self._require_owner(item, request)
            if item.get("latestId", key) != key:
                raise Conflict("历史稿件保留原始记录，请打开最新版本")
            if not variant_id:
                if url and url.strip():
                    raise HTTPException(422, "请先选择对应的平台稿件，再登记作品链接")
                if not item.get("manualPublication") and studio_variant(item):
                    raise Conflict("稿件已有平台版本，请刷新日历后确认")
                if published:
                    item["manualPublication"] = {"date": day}
                else:
                    item.pop("manualPublication", None)
                return studio_row(item)

            variant = next((v for v in item["variants"] if v["id"] == variant_id), None)
            if not variant or variant.get("requestOnly"):
                raise Missing("找不到可记录发布的稿件版本")
            self._require_variant_owner(item, variant, request)
            if has_open_conflict(item, variant_id):
                raise Conflict("请先处理稿件协作冲突")
            if variant["status"] != "published":
                self._guard_variant(item, variant, request)
            current = variant.get("receiptSource") == CALENDAR_RECEIPT and variant["status"] == "published"
            link = variant.get("url", "") if current and url is None else ""
            if published and url and url.strip():
                try:
                    link = validate_work_link(variant["platform"], url)
                except ValueError as error:
                    raise HTTPException(422, str(error)) from None
            if current and published and variant.get("date") == day and variant.get("url", "") == link:
                return studio_row(item, variant)
            if variant["revision"] != revision:
                raise Conflict("稿件审核或发布状态已变化，请刷新日历后确认")
            if variant["status"] == "published" and not current:
                raise Conflict("此稿已有发布回执，请在发布记录中核对")
            if published:
                self._retire_schedule(variant)
                variant.update(
                    status="published", date=day, time="", url=link, receiptId="",
                    receiptSource=CALENDAR_RECEIPT, scheduleId="", scheduleRevision="",
                )
            elif current:
                status = "handed_off" if variant.get("packagePath") else "reviewed" if variant.get("reviewedAt") else "draft"
                variant.update(status=status, date="", url="", receiptSource="")
            else:
                return studio_row(item, variant)
            variant["revision"] += 1
            variant["updatedAt"] = datetime.now(timezone.utc).isoformat()
            return studio_row(item, variant)

    def _retire_schedule(self, variant: dict):
        """Leave a calendar draft for history but remove obsolete reminders."""
        if not variant["scheduleId"]:
            return
        with self.web._schedule_lock(), self.web._schedule_file_lock():
            rows = self.web._read_schedule()
            row = next((r for r in rows if r["id"] == variant["scheduleId"]), None)
            if self._calendar_view(variant, row)["status"] == "published":
                raise Conflict("此版本已在日历回填发布，请另存新版本")
            if (
                row
                and row.get("manuscriptVariantId") == variant["id"]
                and row["status"] == "scheduled"
            ):
                if row.get("manualDraftKey") == variant["scheduleRevision"]:
                    row.update(status="draft", time="")
                    self.web._write_schedule(rows)

    def _schedule(self, key: str, variant: dict, req: Transition):
        """Reuse the calendar's manual draft identity. Never enqueue a platform effect."""
        if variant["scheduleId"]:
            existing = next(
                (
                    r
                    for r in self.web._read_schedule()
                    if r.get("id") == variant["scheduleId"]
                ),
                None,
            )
            projection = self._calendar_view(variant, existing)
            if projection.get("calendarStamp") != req.calendarStamp:
                raise Conflict("日历排期已变动，请刷新后重新选择时间")
            if projection is not variant:
                projection.pop("calendarStamp", None)
                variant.update(projection)
        title = variant["title"].strip() or variant["body"].strip()[:20]
        platform = variant["platform"]
        row = self.web._create_schedule(
            self.web.ScheduleItem(
                title=title,
                date=req.date,
                platform=PLATFORMS[platform][0],
                status="scheduled",
                time=req.time,
                note=variant["body"],
                accountId=variant["accountId"],
            ),
            manual_draft={k: variant[k] for k in ("platform", "tags", "media")},
            draft_id=variant["scheduleId"] or None,
            draft_revision=variant["scheduleRevision"] or None,
            editorial_generation=variant_generation(variant) if variant.get("accountId") else None,
        )
        with self.web._schedule_lock(), self.web._schedule_file_lock():
            rows = self.web._read_schedule()
            current = next((r for r in rows if r["id"] == row["id"]), None)
            if (
                not current
                or current.get("manualDraftKey") != row["manualDraftKey"]
                or (
                    variant["scheduleId"]
                    and (current.get("date"), current.get("time"))
                    != (variant["date"], variant["time"])
                )
                or current.get("status") not in ("draft", "scheduled")
                or current.get("manuscriptVariantId") not in (None, variant["id"])
            ):
                raise Conflict("日历排期已变动或属于另一版本，请先核对日历")
            current.update(
                date=req.date,
                time=req.time,
                status="scheduled",
                manuscriptId=key,
                manuscriptVariantId=variant["id"],
            )
            if "editorialGeneration" in variant:
                current["editorialGeneration"] = variant["editorialGeneration"]
            self.web._write_schedule(rows)
        variant.update(
            scheduleId=row["id"],
            scheduleRevision=row["manualDraftKey"],
            date=req.date,
            time=req.time,
            status="scheduled",
        )

    def transition(
        self,
        key: str,
        variant_id: str,
        action: Literal["review", "schedule", "handoff", "record"],
        req: Transition,
        request: Request = None,
    ):
        if action in ("review", "record") and not req.confirmed:
            raise HTTPException(422, "请人工确认当前稿件")
        if action in ("schedule", "record"):
            try:
                date.fromisoformat(req.date)
            except ValueError as error:
                raise HTTPException(422, "请输入有效日期") from error
        with self._store() as store, store.edit(key) as item:
            if action != "record":
                require_source(item)
            variant = variant_by_id(item, variant_id, req.revision)
            if variant["requestOnly"]:
                raise Conflict("此版本尚待改写，请完成后再审核")
            self._guard_variant(item, variant, request)
            if action != "review" and variant["status"] == "draft":
                raise Conflict("请先人工审核当前版本")
            now = datetime.now(timezone.utc).isoformat()
            platform = variant["platform"]
            account = None if action == "review" else self._action_account(variant) or None
            if action in ("schedule", "handoff"):
                require_publish_allowed(self.web.OPERATING_ACCOUNTS, account)
            if action != "record":
                current = self._content(
                    Content(
                        title=variant["title"],
                        body=variant["body"],
                        media=variant["media"],
                    )
                )
                if current["mediaHashes"] != variant.get("mediaHashes", []):
                    raise Conflict("素材文件已被替换，请重新选择素材并保存、审核")
            if (
                action != "record"
                and platform == "wechat-oa"
                and variant["format"] == "article"
                and missing_cover(item, variant)
            ):
                raise HTTPException(422, "公众号封面待补，不能把原稿正文截图当作封面")
            if action != "record" and platform not in LEGACY_CHANNELS:
                if variant["format"] not in CHANNEL_FORMATS[platform]:
                    raise HTTPException(422, "当前平台不支持此稿件格式")
                if platform == "kuaishou" and variant["format"] == "image":
                    if not variant["media"] or any(
                        Path(path).suffix.lower() not in self.web.IMAGE_EXTS | {".avif"} for path in variant["media"]
                    ):
                        raise HTTPException(422, "快手图文稿请先选择图片，保存后再审核交接")
            if action != "record" and variant["format"] == "video":
                if (
                    len(variant["media"]) != 1
                    or Path(variant["media"][0]).suffix.lower()
                    not in self.web.VIDEO_EXTS
                ):
                    raise HTTPException(
                        422, "视频稿请先生成或选择一条成片，保存后再审核交接"
                    )
            if action == "review" and platform not in LEGACY_CHANNELS and variant["format"] in {"video", "image"}:
                # The package is pinned to these same digests after approval.
                from easel.generation_evidence import file_artifacts, inspect_delivery

                records, _, _ = inspect_delivery(
                    file_artifacts(self.web.OUTPUTS_DIR, variant["media"]), [], [], "", ""
                )
                if any(r["kind"] != variant["format"] for r in records):
                    raise HTTPException(422, "请选用可读取的图片或带视频轨道的成片，并核对本机媒体工具")
                if [r["digest"] for r in records] != variant["mediaHashes"]:
                    raise Conflict("审核期间素材已变化，请重新选择后保存")
            if action != "record":
                generation.check(self, item, variant, request, req.generationReview, enforce=True)
            if action == "review":
                if "editorialGeneration" in variant and not variant["body"].strip():
                    raise Conflict("请先补充正文再审核")
                if variant["status"] != "draft":
                    raise Conflict("此版本已经审核")
                variant.update(status="reviewed", reviewedAt=now)
            elif action == "schedule":
                self._schedule(key, variant, req)
            elif action == "handoff":
                positions, captions = article_layout(item, variant)
                result = self.web.api_manual_publish_export(
                    platform,
                    self.web.ManualPublishRequest(
                        title=variant["title"],
                        body=variant["body"],
                        tags=variant["tags"],
                        media=variant["media"],
                        reviewed=True,
                        placements=positions,
                        captions=captions,
                        accountId=account,
                        bindingGeneration=variant_generation(variant) if account else None,
                        operationId=f"studio-{key}-{variant_id}-{req.revision}",
                        mediaHashes=variant["mediaHashes"],
                        trackPublication=not variant.get("manualOnly") and (bool(account) or not variant.get("publishTargetChosen")),
                    ),
                    request=request,
                )
                variant.update(status="handed_off", packagePath=result["path"])
            elif variant.get("manualOnly") or (not account and variant.get("publishTargetChosen")):
                if req.url:
                    raise HTTPException(422, "发布目标为「无」时只记录已人工发布")
                self._retire_schedule(variant)
                variant.update(
                    status="published", date=req.date, time="", url="", receiptId="",
                    receiptSource="manual-note", scheduleId="", scheduleRevision="",
                )
            else:
                receipt = self.web._record_manual_publication(
                    platform,
                    self.web.ManualPublishRecord(
                        title=variant["title"],
                        body=variant["body"],
                        date=req.date,
                        url=req.url,
                        reviewed=True,
                        accountId=account,
                    ),
                    editorial_generation=variant_generation(variant) if account else None,
                )
                self._retire_schedule(variant)
                variant.update(
                    status="published",
                    date=receipt["date"],
                    url=receipt["url"],
                    receiptId=receipt["id"],
                    receiptSource="manual-unverified",
                )
            variant.update(revision=variant["revision"] + 1, updatedAt=now)
            if action in {"review", "record"}:
                for extension in installed():
                    extension.on_confirmation(item, variant, action)
        return {**self._view([item], request)[0], "changedVariantId": variant_id}


def routes(web, *, api=None) -> APIRouter:
    if api is None:
        api = ManuscriptAPI(web)
    router = APIRouter(prefix="/api/manuscripts", tags=["manuscripts"])
    router.get("")(api.list_manuscripts)
    router.get("/publish-targets")(api.publish_targets)
    from web.manuscript_feedback import register as register_feedback
    register_feedback(router, api)
    router.get("/{key}")(api.get_manuscript)
    router.post("/{key}/editorial-labels")(api.classify)
    router.get("/{key}/images.zip")(api.download_images)
    router.post("/{key}/images.zip")(api.download_current_images)
    router.post("")(api.create_manuscript)
    router.put("/{key}/variants")(api.put_variant)
    router.put("/{key}/variants/{variant_id}/target-account")(api.choose_target)
    router.get("/{key}/variants/{variant_id}/wechat-draft")(api.wechat_draft_status)
    router.get("/{key}/variants/{variant_id}/body.md")(api.download_body)
    router.post("/{key}/variants/{variant_id}/generation-check")(api.generation_check)
    router.post("/{key}/variants/{variant_id}/wechat-draft")(api.wechat_draft)
    router.post("/{key}/variants/{variant_id}/finalize-wechat")(api.finalize_wechat)
    router.post("/{key}/variants/{variant_id}/{action}")(api.transition)
    return router
