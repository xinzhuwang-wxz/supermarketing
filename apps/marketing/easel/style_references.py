"""Account package media references reuse the library's version and usage checks."""

from io import BytesIO
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from PIL import Image, ImageOps
from pydantic import BaseModel, Field, model_validator

from . import sku_library
from .shared_objects import load_blob

StyleStep = Literal["cover", "opening"]
LABELS = {"example": "账号正反例", "cover": "封面配色参考", "opening": "视频开场时长参考"}


class StyleReference(BaseModel):
    step: StyleStep
    assetId: UUID
    assetVersion: int = Field(ge=1)
    start: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    end: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_time(self):
        if self.step == "cover":
            if self.start is not None or self.end is not None:
                raise ValueError("封面参考无需时码")
        elif self.start is None or self.end is None or not 0.25 <= self.end - self.start <= 30:
            raise ValueError("请选择 0.25 至 30 秒的视频片段")
        return self


def allowed_asset(db, account, reference):
    asset = sku_library.allow(db, reference["assetId"], "production", account)
    if asset["version"] != reference["assetVersion"]:
        raise HTTPException(409, "风格参考的素材版本已变化，请重新选择")
    if reference["step"] == "example":
        from .package_examples import check_source

        check_source(db, asset, account, reference)
        return asset
    prefix = "image/" if reference["step"] == "cover" else "video/"
    if not asset["mime"].startswith(prefix):
        raise HTTPException(422, "参考素材类型与制作步骤不符")
    return asset


def reference_media(root, account, reference):
    with sku_library.connect(root) as db:
        asset = allowed_asset(db, account, reference)
        return asset["mime"], load_blob(db, "blob", asset["digest"])


def validate_references(root, account, references):
    from .capture_returns import media_info

    if len({ref["step"] for ref in references}) != len(references):
        raise HTTPException(422, "每个步骤只能设置一项风格参考")
    for ref in references:
        mime, data = reference_media(root, account, ref)
        if mime.startswith("video/"):
            media = media_info(data)
            if media["kind"] != "video" or ref["end"] > media["duration"] + 0.001:
                raise HTTPException(422, "参考片段超出视频实际时长")


def preview(root, account, reference):
    from .creative_media import video_excerpt

    mime, data = reference_media(root, account, reference)
    if reference["step"] == "opening":
        data, _ = video_excerpt(data, (reference["start"], reference["end"]))
        return "video/mp4", data
    return mime, data


def cover_image(source, size, reference_bytes=None):
    source = source.convert("RGB")
    if reference_bytes is None:
        return ImageOps.fit(source, (size, size))
    with Image.open(BytesIO(reference_bytes)) as reference:
        palette = reference.convert("RGB").resize((64, 64)).quantize(colors=5)
        dominant = max(palette.getcolors(), key=lambda entry: entry[0])[1]
        rgb = palette.getpalette()[3 * dominant : 3 * dominant + 3]
    border = max(1, round(size * 0.035))
    inner_size = size - 2 * border
    cover = ImageOps.fit(source, (inner_size, inner_size))
    return ImageOps.expand(cover, border=border, fill=tuple(rgb))
