"""Account-specific judgments pinned to locations in authorized production assets."""

from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import asset_knowledge, asset_media, sku_library
from .shared_objects import load_blob


class ExampleSource(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    assetId: UUID
    assetVersion: int = Field(ge=1, strict=True)
    accountId: UUID
    bindingGeneration: int = Field(ge=0, strict=True)
    accessVersion: str = Field(pattern=r"^[a-f0-9]{64}$")
    kind: Literal["text", "image", "video", "audio"]


class Example(ExampleSource):
    step: Literal["example"]
    polarity: Literal["positive", "negative"]
    purpose: str = Field(min_length=1, max_length=240, pattern=r"\S")
    reason: str = Field(min_length=1, max_length=1000, pattern=r"\S")
    paragraph: int | None = Field(default=None, ge=1, strict=True)
    region: tuple[float, float, float, float] | None = None
    seconds: tuple[float, float] | None = None

    @model_validator(mode="after")
    def locate(self):
        if sum(x is not None for x in (self.paragraph, self.region, self.seconds)) != 1:
            raise ValueError("请选择一处案例位置")
        if self.kind == "image":
            if self.region:
                left, top, right, bottom = self.region
                if 0 <= left < right <= 1 and 0 <= top < bottom <= 1:
                    return self
        elif self.kind == "text":
            if self.paragraph:
                return self
        elif self.seconds and 0 <= self.seconds[0] < self.seconds[1]:
            return self
        raise ValueError("请核对案例段落、图片区域或起止秒数")


def media_kind(asset):
    prefix = asset["mime"].split("/")[0]
    if prefix in ("image", "video", "audio"):
        return prefix
    # The library deliberately serves non-media uploads as octet-stream.
    if asset["name"].lower().endswith((".txt", ".md")):
        return "text"
    raise HTTPException(422, "请选择 TXT、Markdown、图片、视频或音频原件")


def paragraphs(data):
    try:
        if len(data) > 1024 * 1024 or b"\x00" in data:
            raise ValueError
        lines = [s.strip() for s in data.decode("utf-8-sig").splitlines() if s.strip()]
        if not lines:
            raise ValueError
        return lines
    except ValueError as exc:
        raise HTTPException(422, "请使用有正文且不超过 1 MB 的 UTF-8 文本") from exc


def check_source(db, asset, account, ref):
    if ref["accountId"] != account:
        raise HTTPException(403, "案例属于其他账号，请在本号重新选择素材")
    if asset_knowledge.access_version(db, asset) != ref["accessVersion"]:
        raise HTTPException(409, "案例素材、来源、事实或授权已变化，请重新选取")
    if media_kind(asset) != ref["kind"]:
        raise HTTPException(422, "案例类型与原件不符")


def check_generation(ref, generation):
    if ref["bindingGeneration"] != generation:
        raise HTTPException(409, "账号绑定已变化，请在当前账号下重新选取案例")


def describe(asset, data):
    kind = media_kind(asset)
    if kind == "text":
        return {"paragraphs": paragraphs(data)}
    info = asset_media.analyze(data)
    if info["kind"] != kind:
        raise HTTPException(422, "媒体实物类型与上传类型不符")
    return {"duration": info.get("duration")}


def check_location(ref, info):
    if ref["kind"] == "text" and ref["paragraph"] > len(info["paragraphs"]):
        raise HTTPException(422, "所选段落超出原文范围")
    if ref["kind"] in ("video", "audio") and ref["seconds"][1] > info["duration"]:
        raise HTTPException(422, "所选片段超出原件实际时长")


def validate(root, account, generation, examples):
    from .style_references import allowed_asset

    if not examples:
        return
    with sku_library.connect(root) as db:
        details = {}
        for ref in examples:
            check_generation(ref, generation)
            asset = allowed_asset(db, account, ref)
            if asset["id"] not in details:
                details[asset["id"]] = describe(
                    asset, load_blob(db, "blob", asset["digest"])
                )
            check_location(ref, details[asset["id"]])


def instruction(db, asset, ref):
    location = ""
    if ref["kind"] == "text":
        number = ref["paragraph"]
        excerpt = paragraphs(load_blob(db, "blob", asset["digest"]))[number - 1]
        location = f"第 {number} 段「{excerpt}」"
    elif ref["kind"] == "image":
        location = "图片左上至右下区域 " + "、".join(f"{v:.2%}" for v in ref["region"])
    else:
        start, end = ref["seconds"]
        location = f"{start:g}–{end:g} 秒"
    judgment = "正例 · 借鉴" if ref["polarity"] == "positive" else "反例 · 避免"
    return (
        f"{judgment} · {asset['name']}（{asset['id']} v{asset['version']}）{location}"
        f" · 用途：{ref['purpose']} · 理由与修改建议：{ref['reason']}"
    )
