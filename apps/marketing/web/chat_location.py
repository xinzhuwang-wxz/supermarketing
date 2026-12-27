"""Version-bound, user-selected text and local media references for the chat desk."""

import hashlib
import re

from fastapi import HTTPException

from easel import asset_media
from easel.manuscripts import _fingerprint
from web.output_access import media_file


def paragraphs(variant):
    # Split exceptionally long unbroken paragraphs into selectable excerpts.
    index = 0
    for match in re.finditer(r"[^\r\n]{1,1600}", variant["body"]):
        text = match[0]
        if text.strip():
            index += 1
            key = _fingerprint([variant["id"], variant["revision"], match.start(), text])
            yield dict(key=f"p:{index}:{key}", text=text, offset=match.start())


def paragraph(variant, location):
    for row in paragraphs(variant):
        if row["key"] == location:
            return row
    raise HTTPException(409, "选段与原稿不一致，请重新选择")


def media_info(web, request, variant, number):
    files = variant.get("media") or []
    hashes = variant.get("mediaHashes") or []
    if not 1 <= number <= min(len(files), len(hashes)):
        raise HTTPException(409, "请选择本稿已有的图片或视频")
    path = files[number - 1]
    file = media_file(web, request, path)
    limit = 128 * 1024 * 1024
    if file.stat().st_size > limit:
        raise HTTPException(413, "媒体超过 128 MB，请在本机查看后用文字说明位置")
    with file.open("rb") as stream:
        content = stream.read(limit + 1)
    digest = hashlib.sha256(content).hexdigest()
    if len(content) > limit or digest != hashes[number - 1]:
        raise HTTPException(409, "原稿媒体已变化，请回到稿件重新核对")
    data = asset_media.analyze(content)
    if data["kind"] not in ("image", "video"):
        raise HTTPException(422, "请选择可预览的图片或视频")
    info = dict(kind=data["kind"], number=number, width=data["width"], height=data["height"])
    if data["kind"] == "video":
        info["durationMs"] = round(data["duration"] * 1000)
    return dict(path=path, key=f"{data['kind'][0]}:{number}:{digest}", **info)


def evidence(web, request, variant, location):
    if location.startswith("p:"):
        row = paragraph(variant, location)
        return dict(kind="paragraph", number=int(location.split(":")[1]), text=row["text"])
    parts = location.split(":")
    kind, number = parts[:2]
    info = media_info(web, request, variant, int(number))
    info.pop("path")
    if info.pop("key") != ":".join(parts[:3]):
        raise HTTPException(409, "所选素材已变化，请重新核对")
    values = list(map(int, parts[3:]))
    if kind == "i" and len(values) == 4:
        x, y, width, height = values
        if width and height and x + width <= 100 and y + height <= 100:
            return dict(info, regionPercent=dict(left=x, top=y, width=width, height=height))
    if kind == "v" and len(values) == 2 and values[0] < values[1] <= info["durationMs"]:
        return dict(info, startMs=values[0], endMs=values[1])
    raise HTTPException(422, "请核对所选区域或视频时间范围")
