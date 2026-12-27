"""Build a draft from a saved idea and share the same revision commands with MCP."""

from __future__ import annotations

import hmac
import re
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, ValidationError

from easel import editorial_commands as cmd
from easel import manuscript_edits as edits
from easel import operating_accounts_api as accounts
from easel.manuscript_channels import Channel, initial_format
from easel.manuscripts import Conflict, Missing, _fingerprint
from web.manuscript_extensions import content_changed, require_source, missing_cover
from web.output_access import require_export_media
from web import manuscript_generation as generation
from web.manuscripts import Content, ManuscriptAPI, Original, Variant, article_layout


class Create(cmd.Command):
    requestId: cmd.RequestId
    ideaRevision: cmd.Revision
    platform: Channel
    accountId: str = Field(default="", max_length=64)
    bindingGeneration: int | None = Field(default=None, ge=0)


class AgentCommand(cmd.Command):
    tool: Literal["editorial_read", "editorial_edit", "editorial_source"]
    arguments: dict


def _variant(item, vid):
    for variant in item["variants"]:
        if variant["id"] == vid:
            return variant
    raise Missing("平台稿件不存在")


def _receipt(item):
    data = item.get("creationReceipt")
    if not data or not data.get("ideaId"):
        return None
    if not item["variants"]:
        raise Conflict("选题首稿缺失，请先核对稿库")
    return {
        **{key: data[key] for key in ("ideaId", "requestId", "ideaRevision", "platform", "accountId", "bindingGeneration")},
        "manuscriptId": item["id"], "variantId": item["variants"][0]["id"],
    }


def _source_body(body: str, source: str) -> str:
    try:
        url = urlsplit(source)
        if not url.hostname or url.username is not None or any(ord(c) < 32 for c in source):
            raise ValueError
        _ = url.port
    except ValueError:
        raise HTTPException(422, "请提供有效的出处链接") from None
    line = "出处：" + source
    if line in body.splitlines():
        return body
    separator = re.search(r"\r?\n[ \t]*\r?\n", body)
    end = separator.start() if separator else len(body)
    return body[:end] + ("\n" if end else "") + line + body[end:]


def _apply(item, variant, command, *, agent="", prepare=None):
    actor = dict(actor=f"Agent/{agent}" if agent else "工作室编辑", actor_kind="agent" if agent else "human",
                 request_id=command.requestId, base_revision=command.baseRevision, rationale=command.rationale)
    vid = variant["id"]
    if isinstance(command, cmd.Lock):
        return edits.set_edit_lock(item, vid, locked=command.locked, **actor)
    if isinstance(command, cmd.Undo):
        return edits.undo_edit(item, vid, target_revision=command.targetRevision, **actor)
    if isinstance(command, cmd.Resolve):
        return edits.resolve_edit(item, vid, conflict_id=command.conflictId, decision=command.decision,
                                  title=command.title, body=command.body, summary=command.summary,
                                  media_choice=command.mediaChoice, placements=command.placements,
                                  source_checked=command.sourceChecked, **actor)
    if isinstance(command, cmd.Source):
        base = edits.get_edit_history(item, vid)["snapshots"].get(str(command.baseRevision))
        if not base:
            raise Conflict("共同版本不可用，请先读取稿件")
        body = _source_body(base["body"], command.source)
        return edits.apply_edit(item, vid, body=body, source=command.source, prepare=prepare, **actor)
    fields = command.model_dump(include={"summary", "media", "placements", "coverMissing", "captions",
                                         "imageEvidence", "visualReview"}, exclude_unset=True)
    if command.title is None and command.body is None and not fields:
        raise HTTPException(422, "请提交标题、正文、摘要或配图")
    return edits.apply_edit(item, vid, title=command.title, body=command.body, fields=fields,
                            prepare=prepare, **actor)


class Desk(ManuscriptAPI):
    def receipts(self, request: Request, iid: str | None = None, requestId: str | None = None,
                 ideaRevision: int | None = None):
        active = accounts.selected_account(self.web.OPERATING_ACCOUNTS, request)
        with self._store() as store:
            return [
                receipt for item in store.list()
                if (receipt := _receipt(item))
                and (iid is None or receipt["ideaId"] == iid)
                and (requestId is None or receipt["requestId"] == requestId)
                and (ideaRevision is None or receipt["ideaRevision"] == ideaRevision)
                and receipt["accountId"] in ("", active)
            ]

    def create(self, iid: str, req: Create, request: Request):
        with self._store() as store, self.web._ideas_file_lock():
            self._editorial_account(req.platform, req.accountId, req.bindingGeneration, request)
            receipt = dict(ideaId=iid, **req.model_dump())
            existing = store.list()
            for item in existing:
                prior = _receipt(item)
                if prior and prior["requestId"] == req.requestId:
                    if any(prior[k] != v for k, v in receipt.items()):
                        raise Conflict("该请求已用于其他选题、版本或账号")
                    return prior
            matches = [row for row in self.web._read_ideas() if row.get("id") == iid]
            if not matches:
                raise Missing("选题不存在")
            if len(matches) != 1 or matches[0].get("revision", 1) != req.ideaRevision:
                raise Conflict("选题已变更，请刷新后再建稿")
            idea = self.web._public_idea(matches[0])
            if idea.get("accountId") and idea["accountId"] != req.accountId:
                raise HTTPException(403, "请使用选题所属的经营账号")
            copy = {"title": idea["title"], "body": idea.get("note", "")}
            if len(copy["title"]) > 1000 or len(copy["body"]) > 100000:
                raise HTTPException(422, "选题标题或备注超出稿件长度限制")
            # Latest-version lineage is independent for each platform and owner.
            original = self._content(Original(
                **copy, source="选题库", sourceId=f"{iid}:{req.platform}:{req.accountId or 'manual'}",
                sourceVersion=(str(req.ideaRevision) if not req.accountId else f"{req.ideaRevision}:{req.bindingGeneration}"),
                metadata={"platform": req.platform, "idea": idea, "ideaId": iid, "ideaRevision": req.ideaRevision,
                          **{k: idea[k] for k in ("source", "campaignId", "workId", "feedbackSource") if k in idea},
                          "accountId": req.accountId, "bindingGeneration": req.bindingGeneration},
            ))
            variant = self._content(Variant(**copy, platform=req.platform, accountId=req.accountId, mode="original",
                                            format=initial_format(req.platform)))
            variant.update(editorialGeneration=req.bindingGeneration)
            if req.platform != "wechat-oa":
                for key in ("placements", "captions", "coverMissing"):
                    variant.pop(key)
            for item in existing:
                prior = _receipt(item)
                if prior and all(prior[k] == v for k, v in receipt.items() if k != "requestId"):
                    frozen = {k: item[k] for k in ("generationContract", "generationReport") if k in item}
                    if item["creationReceipt"]["originalFingerprint"] != _fingerprint({**original, **frozen}):
                        raise Conflict("来源选题内容已变更，请检查版本")
                    return prior
            snapshot = generation.freeze(
                self.web.OPERATING_ACCOUNTS, req.platform, req.accountId, outputs=self.web.OUTPUTS_DIR,
                draft_context={"kind": "ordinaryDraft", "origin": "idea", "ideaId": iid,
                               "ideaRevision": req.ideaRevision},
            ) if req.accountId else None
            if snapshot and snapshot["bindingGeneration"] != req.bindingGeneration:
                raise Conflict("建稿期间账号绑定已变化，请核对账号")
            generation.for_original(self.web, original, req.platform, req.accountId, snapshot=snapshot)
            variant["generationContract"] = original["generationContract"]
            return _receipt(store.create(original, initial_variant=variant, creation_receipt=receipt))

    def _lookup(self, key, vid):
        return _fingerprint([str(self.web.OUTPUTS_DIR.resolve()), str(self.web.OPERATING_ACCOUNTS.root.resolve()), key, vid])

    def _scope(self, item, variant, request=None, session=""):
        self._require_variant_owner(item,variant,request)
        parent = self._original_scope(item)
        account = variant["accountId"] or parent.get("accountId","")
        if parent.get("accountId") and account != parent["accountId"]:
            raise HTTPException(403, "协作稿与原稿归属不同，请回到原账号")
        generation = variant.get("editorialGeneration", variant.get("publishTargetGeneration"))
        if account:
            if not variant["accountId"]:
                generation = parent.get("bindingGeneration",0)
            if generation is None:
                generation = (variant.get("generationContract") or {}).get("bindingGeneration")
            if generation is None:
                generation = self.web.OPERATING_ACCOUNTS.get(account)["bindingGeneration"]
            platform = variant["platform"] if variant["accountId"] else parent["platform"]
            self._editorial_account(platform, account, generation, request)
            if request is not None:
                session = accounts.token_digest(request)
            else:
                self._require_session(account, session)
        return dict(manuscriptId=item["id"], variantId=variant["id"], accountId=account,
                    platform=variant["platform"], generation=generation, session=session,
                    ownerEpoch=variant.get("ownerEpoch", 0), createdAt=variant["createdAt"])

    def history(self, key: str, vid: str, request: Request):
        with self._store() as store:
            item = store.get(key)
            variant = _variant(item, vid)
            scope = self._scope(item, variant, request)
            grant = cmd.read_grants().get(self._lookup(key, vid), {})
            return dict(edits.get_edit_history(item, vid), revision=variant["revision"],
                        grantId=grant.get("grantId", "") if grant.get("scope") == scope else "",
                        grantOperations=cmd.grant_history(grant, scope))

    def grant(self, key: str, vid: str, req: cmd.Grant, request: Request):
        with self._store() as store, store.edit(key) as item:
            variant = _variant(item, vid)
            self._require_variant_owner(item, variant, request)
            if req.enabled:
                self._require_open(item, variant)
                require_source(item)
                scope = self._scope(item, variant, request)
            else:
                scope = {}
                if variant["accountId"] and accounts.selected_account(self.web.OPERATING_ACCOUNTS, request) != variant["accountId"]:
                    raise HTTPException(403, "请切换到稿件所属账号")
            with cmd.grant_transaction() as grants:
                record = grants.setdefault(self._lookup(key, vid), {})
                cmd.change_grant(record, req, scope, variant["revision"])
                prior = record["operations"][req.requestId]
                same = record.get("scope") == scope and prior["grantId"] == record.get("grantId")
                return {"grantId": record["grantId"] if same else ""}

    def _change(self, item, variant, command, *, agent="", request=None):
        previous = variant.copy()

        def check_media(media):
            if media and not agent:
                account = variant["accountId"] or self._original_scope(item).get("accountId", "")
                require_export_media(self.web, request, media, package_account=account)

        def prepare(base, copy, fields):
            if request is None or agent:
                raise Conflict("配图和摘要需要人工修改")
            if fields.keys() == {"summary"}:
                return {"summary": fields["summary"] or ""}
            media = fields.get("media", base["media"])
            if media is None or len(set(media)) != len(media):
                raise Conflict("请核对素材列表，移除重复配图")
            check_media(media)
            data = {**copy, **fields, "media": media, "platform": base["platform"], "format": base["format"]}
            for key in ("placements", "captions", "imageEvidence"):
                if key not in fields:
                    data[key] = {k: v for k, v in (data[key] or {}).items() if k in media}
            data.pop("mediaHashes")
            try:
                normalized = self._content(Variant(**data))
            except ValidationError:
                raise HTTPException(422, "请核对稿件摘要、配图和图源信息") from None
            if normalized["media"] != media:
                raise Conflict("请使用内容库中的原始路径")
            if base["revision"] != variant["revision"]:
                known = dict(zip(base["media"], base["mediaHashes"]))
                if any(path in known and known[path] != digest
                       for path, digest in zip(media, normalized["mediaHashes"])):
                    raise Conflict("原图内容已变化，请刷新后重新核对")
            generation.retain_image_evidence(item, base, normalized)
            layout, _ = article_layout(item, normalized)
            normalized["placements"] = layout or None
            normalized["coverMissing"] = True if media and layout is not None and missing_cover(item, normalized) else None
            if normalized.get("visualReview") == base.get("visualReview") and any(
                normalized.get(k) != base.get(k) for k in ("mediaHashes", "placements", "coverMissing")
            ):
                normalized["visualReview"] = None
            return {k: normalized.get(k) or None for k in edits.MEDIA_FIELDS if k not in ("media", "mediaHashes")} | {
                "media": media, "mediaHashes": normalized["mediaHashes"], "summary": data.get("summary") or "",
            }

        result = _apply(item, variant, command, agent=agent, prepare=prepare)
        if previous["revision"] != variant["revision"]:
            self._require_open(item, previous)
            require_source(item)
            check_media(variant["media"])
            current = self._content(Content(title=variant["title"], body=variant["body"], media=variant["media"]))
            if current["mediaHashes"] != variant.get("mediaHashes", []):
                raise Conflict("素材已变化，请重新选择素材并保存、审核")
            article_layout(item, variant)
            if result["reviewInvalidated"]:
                if variant.get("generationContract"):
                    generation.reset(item, variant, self.web.OUTPUTS_DIR)
                content_changed(variant)
                self._retire_schedule(previous)
        return result

    def edit(self, key: str, vid: str, req: cmd.Edit | cmd.Lock | cmd.Undo | cmd.Resolve, request: Request):
        with self._store() as store, store.media_lock(), store.edit(key) as item:
            variant = _variant(item, vid)
            self._scope(item, variant, request)
            return self._change(item, variant, req, request=request)

    def agent(self, req: AgentCommand, request: Request):
        grant_id, _, token = request.headers.get("x-editorial-grant", "").partition(".")
        try:
            command = cmd.AGENT_TOOLS[req.tool][0].model_validate(req.arguments)
        except ValidationError:
            raise HTTPException(422, "请核对协作命令和参数") from None

        def authorize():
            try:
                record = cmd.grant_for(cmd.read_grants(), grant_id)
            except ValueError:
                raise HTTPException(403, cmd.DENIED) from None
            if not token.isascii() or not hmac.compare_digest(record["token"], token):
                raise HTTPException(403, cmd.DENIED)
            return record["scope"]

        with self._store() as store:
            scope = authorize()
            key, vid = scope["manuscriptId"], scope["variantId"]
            with store.media_lock(), store.edit(key) as item:
                # The same manuscript lock serializes revocation and agent commits.
                variant = _variant(item, vid)
                if (authorize() != scope or cmd.read_grants().get(self._lookup(key, vid), {}).get("grantId") != grant_id
                        or self._scope(item, variant, session=scope["session"]) != scope):
                    raise HTTPException(403, "稿件账号或授权已变化，请重新授权")
                if isinstance(command, cmd.Read):
                    history = edits.get_edit_history(item, vid)
                    operation = history["operations"].get(command.requestId)
                    view = self._view([item])[0]
                    current = _variant(view, vid)
                    actions = list(cmd.AGENT_TOOLS)
                    if current["status"] == "published" or item["latestId"] != key:
                        actions = ["editorial_read"]
                    return dict(
                        allowedActions=actions, authorized=True, locked=bool((history["lock"] or {}).get("locked")),
                        limits={"humanReviewRequired": True, "canPublish": False, "canResolve": False,
                                "canDelegate": False, "canSchedule": False},
                        manuscriptId=key, variantId=vid,
                        original={k: item[k] for k in ("title", "body", "source", "sourceId", "sourceVersion")},
                        variant={k: current[k] for k in ("title", "body", "revision", "status", "platform", "accountId")},
                        generationContract=generation.contract_summary(variant["generationContract"])
                            if variant.get("generationContract") else None,
                        generationReport=generation.current_report(variant),
                        receipt=operation["result"] if operation else None,
                        conflict=edits.has_open_conflict(item, vid),
                    )
                return self._change(item, variant, command, agent=grant_id + "/" + req.tool)


def routes(web) -> APIRouter:
    api = Desk(web)
    router = APIRouter(prefix="/api", tags=["editorial"])
    router.get("/ideas/manuscripts")(api.receipts)
    router.get("/ideas/{iid}/manuscripts")(api.receipts)
    router.post("/ideas/{iid}/manuscripts")(api.create)
    base = "/manuscripts/{key}/variants/{vid}/edits"
    from web.manuscript_versions import register
    register(router, api, base)
    router.get(base)(api.history)
    router.post(base)(api.edit)
    router.put(base + "/grant")(api.grant)
    router.post("/editorial/agent")(api.agent)
    return router
