"""HTTP entry points for topic editing. The domain ledger owns all state changes."""

from contextlib import contextmanager
import sqlite3
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, StrictInt

from easel import feedback_observations, operating_accounts_api
from easel.idea_records import IdeaError, IdeaRecords, public_fields
from web import chat_generation, chat_object

IDEA_STATUSES = {"pending", "doing", "done"}


class PlanningLinks(BaseModel):
    accountId: str = Field(default="", max_length=128)
    campaignId: str = Field(default="", max_length=128)
    workId: str = Field(default="", max_length=128)

    def updated_links(self, directory):
        links = {key: getattr(self, key).strip() for key in
                 ("accountId", "campaignId", "workId") if key in self.model_fields_set}
        if links.get("accountId"):
            directory.get(links["accountId"])
        return links


class IdeaItem(PlanningLinks):
    fromDiscussion: chat_object.Discussion | None = None
    bindingGeneration: StrictInt | None = Field(default=None, ge=0)
    revision: StrictInt | None = Field(default=None, ge=1)
    title: str
    note: str = ""
    source: str = ""
    status: str = "pending"
    requestId: UUID | None = None


class IdeaFeedbackSource(BaseModel):
    reportId: UUID
    publicationId: UUID


class IdeaAPI:
    def __init__(self, web):
        self.web = web

    @property
    def directory(self):
        return self.web.OPERATING_ACCOUNTS

    @contextmanager
    def ledger(self):
        try:
            yield IdeaRecords(self.web.IDEAS_FILE, self.directory.root, self.web._calendar_ops())
        except IdeaError as exc:
            raise HTTPException(exc.status, str(exc)) from None
        except (OSError, sqlite3.Error):
            raise HTTPException(500, "选题记录暂时不可用，请检查存储空间和权限后查回原请求") from None

    def read(self):
        with self.ledger() as ledger:
            return ledger.read()

    @contextmanager
    def lock(self):
        # Existing calendar and draft commands lock the source until their own writes commit.
        with self.ledger() as ledger, ledger.storage.calendar_lock(ledger.path):
            yield

    def public(self, item, request=None, *, viewer=None):
        result = public_fields(item)
        if "chatSource" in result:
            ref = result["chatSource"]["objectRef"]
            if viewer is None and request is not None:
                scope = chat_generation.account_scope(self.web, request)
                viewer = (scope["accountId"] or "", scope["bindingGeneration"])
            if viewer != (ref["accountId"], ref["bindingGeneration"]):
                result.pop("chatSource")
        return result

    def require_owner(self, item, request):
        if request is not None and item.get("accountId"):
            if item["accountId"] != operating_accounts_api.selected_account(self.directory, request):
                raise HTTPException(403, "请切换到选题所属的经营账号")

    def check(self, account, request, generation):
        if request is not None:
            self.web._calendar_owner(account, request, generation=generation, check_generation=True)

    def viewer(self, request):
        active = operating_accounts_api.selected_account(self.directory, request) if request is not None else None
        return active or "", self.directory.get(active)["bindingGeneration"] if active else None

    async def api_ideas_list(self, request: Request = None, response: Response = None):
        viewer = self.viewer(request)
        active, generation = viewer
        result = []
        for item in self.read():
            if request is None or not item.get("accountId") or item["accountId"] == active:
                row = self.public(item, viewer=viewer)
                if active and item.get("accountId"):
                    row["bindingGeneration"] = generation
                result.append(row)
        if self.viewer(request) != viewer:
            raise HTTPException(409, "账号或绑定已变化，请重新读取选题")
        if response is not None:
            response.headers["Cache-Control"] = "private, no-store"
        return result

    def api_idea_receipt(self, request_id: UUID, request: Request, response: Response, accountId: str = "",
                bindingGeneration: int | None = None):
        self.check(accountId, request, bindingGeneration)
        with self.ledger() as ledger:
            result = ledger.lookup(str(request_id), accountId, (bindingGeneration or 0) if accountId else None)
        if "idea" in result:
            result["idea"] = self.public(result["idea"], request)
        self.check(accountId, request, bindingGeneration)
        response.headers["Cache-Control"] = "private, no-store"
        return dict(result, requestId=str(request_id), accountId=accountId, bindingGeneration=bindingGeneration)

    async def api_ideas_create(self, req: IdeaItem, request: Request = None):
        content = {"title": req.title.strip() or "未命名选题", "note": req.note, "source": req.source,
                   "status": req.status if req.status in IDEA_STATUSES else "pending",
                   **req.updated_links(self.directory)}
        if req.fromDiscussion:
            content.update(chatSource=req.fromDiscussion.source(req, self.web, request), source="Agent 讨论")
        self.require_owner(content, request)
        self.check(content.get("accountId"), request, req.bindingGeneration)

        def validate(item, is_new):
            if is_new and req.fromDiscussion:
                req.fromDiscussion.verify(self.web, request)
            self.require_owner(item, request)
            self.check(item.get("accountId"), request, req.bindingGeneration)

        with self.ledger() as ledger:
            row = ledger.create(content, str(req.requestId) if req.requestId else None,
                                (req.bindingGeneration or 0) if content.get("accountId") else None, validate)
        return self.public(row, request)

    async def api_ideas_update(self, iid: str, req: IdeaItem, request: Request = None):
        if req.fromDiscussion:
            raise HTTPException(409, "选题保留原讨论及其经营账号")
        values = {"note": req.note, "source": req.source, **req.updated_links(self.directory)}
        if req.title.strip():
            values["title"] = req.title.strip()
        if req.status in IDEA_STATUSES:
            values["status"] = req.status

        def validate(item, account):
            self.require_owner(item, request)
            self.check(account, request, req.bindingGeneration)
            if request is not None and item.get("accountId") and account != item["accountId"]:
                raise HTTPException(409, "已归属的选题保留原账号")

        with self.ledger() as ledger:
            row = ledger.edit(iid, values, req.revision, req.bindingGeneration, str(req.requestId) if req.requestId else None,
                              validate, require_revision=request is not None)
        return self.public(row, request)

    def api_idea_feedback_source(self, iid: str, req: IdeaFeedbackSource, request: Request):
        self.web._require_restored_outputs()

        def active():
            return operating_accounts_api.selected_account(self.directory, request)

        account = active()
        if not account:
            raise HTTPException(403, "请先选择报告的经营账号")
        generation = self.directory.get(account)["bindingGeneration"]
        store = feedback_observations.Feedback(self.directory)
        report = store.reproduce(account, req.reportId)["report"]
        manifest = report["inputManifest"]
        publication_id = str(req.publicationId)
        if manifest["scope"] != "work" or not any(row["publicationId"] == publication_id for row in manifest["inputs"]):
            raise HTTPException(409, "所选作品不在来源报告的冻结输入中")
        with store.db() as db:
            publication = store.publication(db, account, req.publicationId)
        source = {"reportId": str(req.reportId), "publicationId": publication_id,
                  "inputManifestSha256": report["inputManifestSha256"], "workLink": publication["workLink"],
                  "windowStart": manifest["windowStart"], "windowEnd": manifest["windowEnd"]}

        def valid():
            return active() == account and self.directory.get(account)["bindingGeneration"] == generation

        with self.ledger() as ledger:
            idea = ledger.attach_report(iid, account, source, valid)
        return self.public(idea, request)

    async def api_ideas_delete(self, iid: str, revision: int | None = None, request: Request = None,
                     bindingGeneration: int | None = None, requestId: UUID | None = None):
        def validate(row):
            self.require_owner(row, request)
            self.check(row.get("accountId"), request, bindingGeneration)

        with self.ledger() as ledger:
            return ledger.delete(iid, revision, bindingGeneration, str(requestId) if requestId else None, validate,
                                 require_revision=request is not None)

    def routes(self):
        router = APIRouter()
        router.get("/api/ideas")(self.api_ideas_list)
        router.get("/api/ideas/requests/{request_id}")(self.api_idea_receipt)
        router.post("/api/ideas")(self.api_ideas_create)
        router.put("/api/ideas/{iid}")(self.api_ideas_update)
        router.put("/api/ideas/{iid}/feedback-source")(self.api_idea_feedback_source)
        router.delete("/api/ideas/{iid}")(self.api_ideas_delete)
        return router
