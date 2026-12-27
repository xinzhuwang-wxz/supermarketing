"""Human confirmation of one recorded suggestion against one delegated manuscript."""

import hmac
import re

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field

from easel import editorial_commands as cmd
from easel import manuscript_edits as edits
from easel.article_copy import article_text
from easel.manuscripts import _fingerprint
from web.business_access import checked_scope
from web import chat_location
from web.chat_object import Discussion, ObjectRef, manuscript, task_for
from web.editorial_desk import Desk, _source_body, _variant


class Review(Discussion):
    source_url: str = Field(alias="source", default="", max_length=4096, pattern=r"^(?:https?://[^\s]+)?$")
    requestId: str = Field(default="", max_length=128)
    preview: str = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")


def _suggestion(events, base, location):
    reply = ""
    for event in events:
        if event["event"] in ("token", "replace") and isinstance(event["data"], str):
            reply = (reply if event["event"] == "token" else "") + event["data"]
    markers = re.findall(r"^\s*(建议标题|原句|改为)[：:](.*)$", reply, re.M)
    fields = [label for label, _ in markers]
    if fields not in (["建议标题"], ["原句", "改为"]):
        return None
    after = markers[-1][1].strip()
    if (not after or len(after) > 2000 or article_text(after) != after
            or re.search(r"(?i)https?[:：]|www\.|\]\(|出处[：:]|来源[：:]|[a-z0-9-]+\.[a-z]{2,}\b", after)):
        return None
    if fields == ["建议标题"]:
        return ("title", base["title"], after, 0) if len(after) <= 1000 else None
    before = markers[0][1].strip()
    if location:
        if not location.startswith("p:"):
            return None
        row = chat_location.paragraph(base, location)
        if before and row["text"].count(before) == 1:
            return "body", before, after, row["offset"] + row["text"].index(before)
    elif before and before in base["body"].strip()[:220] and base["body"].count(before) == 1:
        return "body", before, after, base["body"].index(before)
    return None


def _proposal(req, events, base, operation):
    options = dict(requestId=operation, baseRevision=base["revision"],
                   rationale=f"对话 {req.turnId} · 编辑确认")
    if req.source_url:
        body = _source_body(base["body"], req.source_url)
        if len(body) > 100000:
            raise HTTPException(422, "添加出处后超出稿件长度限制")
        if body == base["body"]:
            raise HTTPException(409, "原稿已经登记该出处")
        return cmd.Source(**options, source=req.source_url), dict(field="source", before="", after="出处：" + req.source_url)
    suggestion = _suggestion(events, base, req.objectRef.location)
    if not suggestion:
        return None, None
    field, before, after, offset = suggestion
    value = base[field][:offset] + after + base[field][offset + len(before):]
    if before == after or article_text(value) != value or len(value) > 100000:
        return None, None
    return cmd.Copy(**options, **{field: value}), dict(field=field, before=before, after=after)


def routes(web):
    router = APIRouter()
    desk = Desk(web)

    @router.post("/api/chat/editorial/locations")
    def locations(ref: ObjectRef, request: Request, response: Response, media: int | None = None):
        if ref.kind != "manuscript":
            raise HTTPException(403, "请从稿件选择位置")
        task_for(web, request, ref)
        variant = manuscript(web, request, ref)
        response.headers["Cache-Control"] = "private, no-store"
        if media is not None:
            result = chat_location.media_info(web, request, variant, media)
        else:
            result = dict(paragraphs=[dict(key=row["key"], text=row["text"])
                                      for row in chat_location.paragraphs(variant)],
                          mediaCount=len(variant.get("media", [])))
        checked_scope(web, request, ref.accountId, ref.bindingGeneration)
        return result

    @router.post("/api/chat/editorial")
    def review(req: Review, request: Request, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        ref = req.objectRef
        if ref.kind != "manuscript":
            raise HTTPException(403, "只能核对当前关联的稿件")
        checked_scope(web, request, ref.accountId, ref.bindingGeneration)
        events = req.completed_events(web, request)
        operation = "chat-" + _fingerprint([req.sessionId, req.turnId, ref.model_dump()])
        if req.confirmed and req.requestId != operation:
            raise HTTPException(409, "操作编号与原轮次不一致，请重新核对")
        with desk._store() as store, store.media_lock(), store.edit(ref.reference) as item:
            variant = _variant(item, ref.id)
            scope = desk._scope(item, variant, request)
            if (scope["accountId"], scope["generation"]) != (ref.accountId, ref.bindingGeneration):
                raise HTTPException(403, "稿件授权范围已变化，请返回原稿")
            record = cmd.read_grants().get(desk._lookup(ref.reference, ref.id), {})
            authorized = bool(record.get("grantId") and record.get("scope") == scope)
            history = edits.get_edit_history(item, ref.id)
            result = dict(requestId=operation, revision=variant["revision"], authorized=authorized,
                          platform=variant["platform"])
            base = history["snapshots"].get(ref.revision)
            if base and ref.location and ref.location.startswith("p:"):
                if any(base.get(field) != variant.get(field) for field in ("accountId", "ownerEpoch", "createdAt")):
                    raise HTTPException(403, "原稿归属已变化，请重新核对")
                result["originalParagraph"] = chat_location.paragraph(base, ref.location)["text"]
            prior = history["operations"].get(operation)
            if prior:
                if prior["actorKind"] != "agent" or not prior["actor"].endswith("/chat/" + req.turnId):
                    raise HTTPException(409, "操作编号已被占用，请回原稿检查")
                if req.confirmed and req.source_url != prior["payload"].get("source", ""):
                    raise HTTPException(409, "本轮已确认另一项修改，请查回本轮操作")
                return dict(result, receipt=prior["result"])
            if ref.location and base and not req.confirmed and base["revision"] != variant["revision"]:
                return dict(result, stale=True)
            if not base or (not req.confirmed and base["revision"] != variant["revision"]):
                raise HTTPException(409, "原稿已有新版本，请回到原稿核对后重新讨论")
            if ref.location:
                if variant["revision"] != base["revision"]:
                    raise HTTPException(409, "所选位置属于旧版，请回到原稿重新选择")
                chat_location.evidence(web, request, variant, ref.location)
                checked_scope(web, request, ref.accountId, ref.bindingGeneration)
            command, diff = _proposal(req, events, base, operation)
            if not authorized:
                if req.confirmed:
                    raise HTTPException(403, cmd.DENIED)
                return dict(result, diff=diff)
            desk._require_open(item, variant)
            if not command:
                if req.confirmed:
                    raise HTTPException(422, "请核对建议或填写已核实的出处")
                return result
            # Bind the preview to this grant lifetime, the recorded reply and exact baseline.
            digest = _fingerprint([command.model_dump(), base, scope, record["grantId"]])
            proof = hmac.digest(record["token"].encode(), digest.encode(), "sha256").hex()
            if not req.confirmed:
                return dict(result, diff=diff, preview=proof)
            if not hmac.compare_digest(req.preview, proof):
                raise HTTPException(409, "授权或改动内容已变化，请重新预览")
            receipt = desk._change(item, variant, command, agent=record["grantId"] + "/chat/" + req.turnId)
            return dict(result, receipt=receipt, revision=variant["revision"])

    return router
