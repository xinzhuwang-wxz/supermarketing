"""Register the local narration renderer without a publishing side effect."""

import base64
from io import BytesIO
from typing import Literal

from collections.abc import Callable
from pathlib import Path
from threading import Lock

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import ConfigDict, Field

from web import manuscript_media as media_scope
from web.output_access import require_export_media, register_render
from easel.art_operations import CoverPlatform
from easel.manuscript_cover import STYLES, cover
from easel.manuscript_video import (
    _FONT,
    _image,
    _ordered_images,
    render_cards,
    render_video,
)


class VideoRequest(media_scope.MediaScope):
    platform: Literal["wechat-oa", "xiaohongshu", "douyin", "kuaishou", "weixin-channels", "bilibili"] | None = None
    model_config = ConfigDict(extra="forbid", strict=True)
    title: str = Field(default="", max_length=120)
    body: str = Field(min_length=1, max_length=1200)
    media: list[str] = Field(default_factory=list, max_length=32)


class CardRequest(VideoRequest):
    platform: CoverPlatform = "xiaohongshu"
    coverTitle: str = Field(default="", max_length=42)
    accent: str = Field(default="", max_length=16)
    coverStyle: Literal["editorial", "focus", "poster", "plain"] | None = None
    coverOnly: bool = False
    title: str = Field(default="", max_length=80)
    media: list[str] = Field(default_factory=list, max_length=16)


def _previews(root, title, body, media, **opts):
    """Preview alternatives without creating new files in the author’s library."""
    sources = _ordered_images(root.resolve(), media[:1])
    art = _image(sources[0]) if sources else None
    previews = {}
    if not _FONT:
        raise RuntimeError("封面制作需要本机中文字体")
    for style in (*STYLES, "plain") if art else STYLES:
        img = cover(
            _FONT,
            opts.get("coverTitle") or title or body.splitlines()[0],
            opts.get("accent", ""),
            opts.get("platform", "xiaohongshu"),
            style,
            art,
        )
        img.thumbnail((660, 480))
        buf = BytesIO()
        img.save(buf, "JPEG", quality=90)
        previews[style] = (
            "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        )
    return {"previews": previews}


def register_manuscript_video(
    app: FastAPI | APIRouter,
    outputs: Callable[[], Path],
    require_outputs: Callable[[], None] | None = None,
) -> None:
    """Run blocking rendering off the event loop, with one encoder per instance."""
    busy = Lock()

    @app.post("/api/manuscripts/image/render")
    def images(data: CardRequest, request: Request) -> dict:
        return render(request, data, render_cards)

    @app.post("/api/manuscripts/image/preview")
    def preview(data: CardRequest, request: Request) -> dict:
        return render(request, data, _previews)

    @app.post("/api/manuscripts/video/render")
    def video(data: VideoRequest, request: Request) -> dict:
        return render(request, data, render_video)

    def render(
        request: Request, data: VideoRequest, produce: Callable[[Path, str, str, list[str]], dict]
    ) -> dict:
        if require_outputs:
            require_outputs()
        if data.accountId and "platform" not in data.model_fields_set:
            raise HTTPException(409, "请刷新并核对当前账号的制作平台")
        if not busy.acquire(blocking=False):
            raise HTTPException(409, "本机正在制作另一份素材，请完成后重试")
        try:
            api = getattr(request.app.state, "manuscript_api", None)
            contract = media_scope.freeze(request, data)

            def guard():
                if require_outputs:
                    require_outputs()
                media_scope.guard(request, data)
                if api:
                    require_export_media(api.web, request, data.media, package_account=data.accountId)

            def before_commit(project, ready):
                guard()
                if isinstance(data, CardRequest):
                    pages = len(list(ready.glob("card-*.jpg")))
                    complete = not data.coverOnly and data.platform != "wechat-oa"
                    media_scope.check_quantity(contract, "images", {"cover": 1, "body": pages - 1}, complete=complete)
                scope = media_scope.receipt(contract) if contract else {
                    "accountId": "", "platform": data.platform,
                }
                register_render(api.web, project, ready, scope)

            guard()
            opts = {}
            if isinstance(data, CardRequest):
                opts = data.model_dump(include={"platform", "coverTitle", "accent", "coverStyle", "coverOnly"},
                                       exclude_unset=True, exclude_none=True)
                if data.coverStyle != "plain":
                    media_scope.check_words(contract, data.coverTitle or data.title)
                if not data.coverOnly and data.platform != "wechat-oa":
                    media_scope.check_words(contract, "", data.body)
            else:
                media_scope.check_quantity(contract, "videos", {"body": 1})
                media_scope.check_words(contract, data.title, data.body)
            if api and produce is not _previews:
                opts["before_commit"] = before_commit
            result = produce(outputs(), data.title, data.body, data.media, **opts)
            media_scope.guard(request, data)
            return result
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(
                503, "本机制作暂不可用，请检查存储空间与文件权限"
            ) from exc
        finally:
            busy.release()
