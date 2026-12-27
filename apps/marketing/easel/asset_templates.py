"""Local still-image templates with independent, replayable receipts per original."""

from io import BytesIO
from pathlib import Path
from typing import Literal
from subprocess import CalledProcessError
from pydantic import Field
from uuid import UUID, uuid4

from fastapi import HTTPException
from PIL import Image, ImageOps, __version__ as pillow_version

from . import asset_knowledge as knowledge
from .shared_objects import load_blob


Shape = Literal["square", "portrait", "wide"]
SIZES = {"square": (1080, 1080), "portrait": (1080, 1440), "wide": (1280, 720)}


class Apply(knowledge.Baseline):
    template: Shape
    override: Shape | None = None
    batchId: UUID

    def dimensions(self):
        return SIZES[self.override or self.template]


class Frame(knowledge.Baseline):
    batchId: UUID
    seconds: float = Field(ge=0, le=86400)
    left: int = Field(ge=0, le=16384)
    top: int = Field(ge=0, le=16384)
    width: int = Field(ge=1, le=4096)
    height: int = Field(ge=1, le=4096)

    def dimensions(self):
        return self.width, self.height


def crop(content, change):
    from .capture_returns import inspect_media, media_info

    meta = media_info(content, display=True)
    if (meta["kind"] != "video" or change.seconds >= meta["duration"]
            or change.left + change.width > meta["width"] or change.top + change.height > meta["height"]
            or meta["width"] * meta["height"] > 40_000_000):
        raise HTTPException(422, "请在原视频时长和画面尺寸内选择近景")
    try:
        data = inspect_media([
            "ffmpeg", "-v", "error", "-protocol_whitelist", "cache,pipe",
            "-format_whitelist", "mov,matroska,webm", "-read_ahead_limit", "-1", "-i", "cache:pipe:0",
            "-ss", str(change.seconds), "-frames:v", "1", "-an", "-sn",
            "-vf", f"format=rgb24,crop={change.width}:{change.height}:{change.left}:{change.top}",
            "-f", "image2pipe", "-vcodec", "png", "pipe:1",
        ], content, timeout=20).stdout
    except CalledProcessError as error:
        raise HTTPException(422, "无法读取此帧，请检查编码和时码") from error
    if not data or len(data) > 32 * 1024 * 1024:
        raise HTTPException(422, "未取得有效近景，请缩小范围或调整时码")
    return data


def render(content, dimensions):
    try:
        with Image.open(BytesIO(content)) as source:
            if source.width * source.height > 40_000_000 or getattr(source, "is_animated", False):
                raise HTTPException(422, "请选择四千万像素以内的静态图")
            oriented = ImageOps.exif_transpose(source)
            result = ImageOps.fit(oriented.convert("RGBA"), dimensions, method=Image.Resampling.LANCZOS)
            output = BytesIO()
            result.info.clear()
            result.save(output, format="PNG")
            return output.getvalue()
    except (OSError, Image.DecompressionBombError, ValueError) as error:
        raise HTTPException(422, "图片无法解码，请检查原件") from error


def apply(directory, request, asset_id, change):
    from . import sku_library as sku

    frame = isinstance(change, Frame)

    def verify(db, account):
        asset = sku.allow(db, asset_id, "research", account)
        if (asset["version"] != change.assetVersion
                or knowledge.access_version(db, asset) != change.accessVersion):
            raise HTTPException(409, "原件或授权已变更，请重新选择")
        if not asset["mime"].startswith("video/" if frame else "image/"):
            raise HTTPException(422, "请核对模板与原件的媒体类型")
        return asset

    with knowledge.scope(directory, request, change) as (db, account, _):
        asset = verify(db, account)
        if db.execute("SELECT 1 FROM asset_command WHERE id=?", (str(change.commandId),)).fetchone():
            previous = knowledge.commit(db, asset, change, change, lambda: {})
            sku.verify_source_bytes(db, sku.allow(db, previous["id"], "research", account))
            return previous
        content = load_blob(db, "blob", asset["digest"])

    width, height = change.dimensions()
    result = crop(content, change) if frame else render(content, (width, height))
    with knowledge.scope(directory, request, change) as (db, account, _):
        current = verify(db, account)
        if current["digest"] != asset["digest"]:
            raise HTTPException(409, "原件已变化，请重新选择")
        acl = sku.access_snapshot(db, asset_id)

        def save():
            child = str(uuid4())
            if frame:
                recipe = (f"原片取帧 v1 · {change.seconds:g} 秒 · 左上 ({change.left}, {change.top})"
                          f" · {width}×{height}")
            else:
                w, h = SIZES[change.template]
                recipe = f"居中裁切 v1 · 模板 {w}×{h}"
                if change.override and change.override != change.template:
                    recipe += f" · 单件调整 {width}×{height}"
                recipe += f" · Pillow/{pillow_version} Lanczos"
            sku.register_asset(
                db, account=account, asset_id=child, data=result,
                filename=f"{Path(asset['name']).stem}-{width}x{height}.png",
                content_type="image/png", sku=asset["sku"], variant=asset["variant"],
                batch=f"套图-{change.batchId}", source=asset["source"], use=asset["use"],
                parent=asset_id, transform=recipe, visibility=acl["visibility"],
                authorized=set(acl["readers"]),
            )
            return {"id": child, "transform": recipe, "parentVersion": asset["version"]}

        return knowledge.commit(db, current, change, change, save)
