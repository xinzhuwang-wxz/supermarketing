"""Draft intake shared by interactive and automated clients, without request/session objects."""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from .article_copy import article_tags, article_text
from . import manuscript_assessment as assessment
from .manual_publish import resolve_media
from .manuscript_channels import Channel, DEFAULT_FORMAT, LEGACY_CHANNELS, initial_format
from .manuscripts import Conflict, Manuscripts, Missing, _fingerprint


class InvalidContent(ValueError):
    """Reject invalid text or media before opening a write transaction."""


class Content(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=1000)
    body: str = Field(default="", max_length=100000)
    media: list[str] = Field(default_factory=list, max_length=32)


class Original(Content):
    sourceGenerationId: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    source: str = Field(default="manual", min_length=1, max_length=128)
    sourceId: str = Field(default="", max_length=512)
    sourceVersion: str = Field(default="", max_length=512)
    metadata: dict = Field(default_factory=dict)


class ImageEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source: str = Field(default="", max_length=2048)
    license: str = Field(default="", max_length=2048)


class VisualReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["source", "chart", "illustration", "none"]
    reason: str = Field(max_length=2000)


class Variant(Content):
    visualReview: VisualReview | None = None
    sourceGenerationId: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    summary: str | None = Field(default=None, max_length=2000)
    imageEvidence: dict[str, ImageEvidence] | None = Field(default=None, max_length=32)
    adaptOperationId: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    captions: dict[str, Annotated[str, Field(max_length=4096)]] | None = Field(default=None, max_length=32)
    coverMissing: StrictBool | None = None
    placements: dict[str, StrictInt] | None = Field(default=None, max_length=32)
    id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    revision: int | None = Field(default=None, ge=1)
    platform: Channel
    accountId: str = Field(default="", max_length=64)
    tags: str = Field(default="", max_length=2000)
    mode: Literal["original", "style", "rewrite", "skill"] = "style"
    skill: str = Field(default="", max_length=512)
    format: Literal["article", "image", "text", "script", "video"] = Field(
        default_factory=lambda data: "article"
        if data["platform"] in LEGACY_CHANNELS
        else DEFAULT_FORMAT[data["platform"]]
    )
    requestOnly: StrictBool = False


@dataclass(frozen=True)
class DraftWriter:
    accounts: object
    outputs: Path
    check_outputs: Callable
    freeze: Callable
    prepare: Callable
    reset: Callable | None = None
    assess: Callable = assessment.assess

    def store(self):
        self.check_outputs()
        return Manuscripts(self.outputs, reset_variant=self.reset)

    def require_account(self, platform, account, generation):
        if not account:
            if generation is not None:
                raise Conflict("无账号稿件不能指定绑定代次")
            return
        directory = self.accounts
        current = directory.get(account)
        if (
            type(generation) is not int
            or current["platform"] != platform
            or current["bindingGeneration"] != generation
        ):
            raise Conflict("经营账号平台或绑定代次已变化，请刷新后核对")
        if current["bound"] and "identity" not in directory.binding_status(account, generation)["actions"]:
            raise Conflict("经营账号授权已失效，请先核对账号绑定")

    def normalize(self, req: Content) -> dict:
        fields = req.model_dump(exclude={"adaptOperationId", "sourceGenerationId"})
        if "visualReview" not in req.model_fields_set:
            fields.pop("visualReview", None)
        for name in ("summary", "imageEvidence"):
            if fields.get(name) is None:
                fields.pop(name, None)
        if not (fields.get("imageEvidence") or {}).keys() <= set(req.media):
            raise InvalidContent("来源和授权说明只能绑定当前配图")
        fields["title"] = article_text(req.title)
        fields["body"] = article_text(req.body)
        if "tags" in fields:
            fields["tags"] = article_tags(fields["tags"])
        if not fields["body"].strip() and not fields["title"].strip():
            raise InvalidContent("标题或正文不能为空")
        root = self.outputs.resolve()
        try:
            paths = resolve_media(root, req.media)
            media = [path.relative_to(root).as_posix() for path in paths]
            hashes = []
            for path in paths:
                with path.open("rb") as stream:
                    hashes.append(file_digest(stream, "sha256").hexdigest())
        except (ValueError, OSError) as error:
            raise InvalidContent("请检查内容库中的图片或视频") from error
        return {**fields, "media": media, "mediaHashes": hashes}

    def commit_initial(self, store, original, variant, receipt, guard):
        """One account fence and one atomic original, initial variant and receipt transaction."""
        guard()
        self.check_outputs()
        self.require_account(variant["platform"],variant["accountId"],variant["editorialGeneration"])
        return store.create(original, initial_variant=variant, creation_receipt=receipt)

    def create_flow_draft(
        self, *, destination, content, trace, evidence, trial, guard, snapshot, expected_digest
    ):
        """Admit one write action. A retry recovers the exact receipt without replacing later edits."""
        account = trace["accountId"]
        generation = trace["bindingGeneration"]
        action = trace["actionId"]
        self.require_account(destination, account, generation)
        original = self.normalize(
            Original(
                **content,
                source="Skills Flow",
                sourceId=action,
                sourceVersion="1",
                metadata={**trace, **evidence},
            )
        )
        variant = self.normalize(
            Variant(
                **content,
                platform=destination,
                accountId=account,
                mode="original",
                format=initial_format(destination),
            )
        )
        variant["editorialGeneration"] = generation
        if destination != "wechat-oa":
            for key in ("placements", "captions", "coverMissing"):
                variant.pop(key)
        if trial:
            return {"preview": "将创建一篇平台待审稿", "platform": destination, **content}

        receipt = {**trace, "requestId": "flow-" + action}
        store = self.store()
        try:
            item = store.get(_fingerprint(["Skills Flow", action, "1"])[:32])
        except Missing:
            self.prepare(original, destination, account, snapshot=snapshot())
            variant["generationContract"] = original["generationContract"]
            if account and original["generationContract"].get("digest") != expected_digest:
                raise Conflict("写作要求与运行快照不一致，请核对原任务")
            item = self.commit_initial(store, original, variant, receipt, guard)
        else:
            frozen = {
                k: item[k]
                for k in ("generationContract", "generationReport", "generationOrigin")
                if k in item
            }
            if "generationContract" in frozen:
                variant["generationContract"] = frozen["generationContract"]
            expected = {
                **receipt,
                "originalFingerprint": _fingerprint({**original, **frozen}),
                "initialVariantFingerprint": _fingerprint(variant),
            }
            if item.get("creationReceipt") != expected or not item.get("variants"):
                raise Conflict("原写稿记录与本次操作不一致，请核查原稿与账号")
            if (
                account
                and expected_digest
                and (frozen.get("generationContract") or {}).get("digest") != expected_digest
            ):
                raise Conflict("原稿写作要求与运行快照不一致，请核对原任务")
            guard()
            self.require_account(destination, account, generation)
        return {"manuscriptId": item["id"], "variantId": item["variants"][0]["id"]}
