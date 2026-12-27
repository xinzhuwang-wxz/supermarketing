"""Verify exact bytes and attribution for a waiting or returned editorial image."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO

from PIL import Image

from .generation_evidence import valid_caption, valid_image_source, valid_license
from .manual_publish import resolve_media
from .manuscript_assessment import image_source


@dataclass(frozen=True)
class CheckedImage:
    body: bytes
    media_type: str


def checked_image(outputs, draft, credit, media, recheck):
    """A preview never imports or creates a file. Recheck the original checkpoint before returning."""
    paths, credits, _ = media
    checksum = credit["sha256"]
    matches = [
        (path, meta)
        for path, meta in zip(paths, credits, strict=True)
        if meta.get("role") == "body" and meta.get("sha256") == checksum
    ]
    if len(matches) != 1:
        raise ValueError("没有唯一可核对的原图，请检查素材和授权")
    path, meta = matches[0]
    source = image_source(meta.get("source"), checksum)
    if not (
        type(meta.get("after")) is int
        and type(credit.get("position")) is int
        and 1 <= meta["after"] <= len(draft["paragraphs"])
        and meta["after"] == credit["position"]
        and all(meta.get(k) == credit.get(k) for k in ("purpose", "caption", "license"))
        and source == credit.get("source")
        and valid_image_source(source, checksum)
        and valid_caption(meta.get("caption"))
        and valid_license(meta.get("license"))
    ):
        raise ValueError("图位、图注或授权有变，请核对原始材料")
    raw = meta.get("content")
    if raw is None:
        (original,) = resolve_media(outputs, [path])
        raw = original.read_bytes()
    if sha256(raw).hexdigest() != checksum:
        raise ValueError("原图摘要已变更")
    with Image.open(BytesIO(raw)) as image:
        mime = Image.MIME.get(image.format)
        if mime not in ("image/jpeg", "image/png", "image/webp"):
            raise ValueError("请核对图片格式")
        image.verify()
    recheck()
    return CheckedImage(raw, mime)
