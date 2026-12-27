"""Local 9:16 narration and 3:4 carousels from manuscript text and library images."""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from easel.art_operations import COVER_FRAMES
from easel.manual_publish import resolve_media
from easel.manuscript_cover import cover
from skills.shared.scripts.subtitle_ops import parse_file

_TTS = Path(__file__).resolve().parents[1] / "skills/shared/scripts/tts.py"
_SIZE = (720, 1280)
_FPS = 25
_FONT = next((name for name in (
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "C:/Windows/Fonts/msyh.ttc",
) if Path(name).is_file()), "")
_FILES = {"video": "vertical.mp4", "audio": "voice.wav", "cover": "cover.jpg",
          "subtitles": "captions.srt", "storyboard": "scenes.json", "script": "script.txt"}


def _script(body: str) -> str:
    """Group short spoken phrases, keeping each caption inside the safe area."""
    body = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", body)
    body = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", body)
    body = re.sub(r"(?m)^\s*#{1,6}\s+", "", body).replace("**", "")
    parts = []
    for sentence in re.split(r"(?<=[。！？!?；;])|[\r\n]+", body):
        sentence = sentence.strip()
        while len(sentence) > 30:
            cut = max(sentence.rfind(c, 8, 29) + 1 for c in "，,：")
            cut = cut or max(sentence.rfind(c, 10, 29) + 1 for c in "、 ") or 30
            parts.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if sentence:
            parts.append(sentence)
    if not parts or not any(c.isalnum() for c in body):
        raise ValueError("请填写可朗读的口播稿")
    if len(parts) > 100 or len(body) > 1200:
        raise ValueError("请将口播稿精简到 1200 字、100 个短句以内")
    return "\n".join(parts)


def _run(args: list[str], work: Path, error: str) -> str:
    try:
        proc = subprocess.run(args, cwd=work, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=360)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("本机制作超时，请缩短口播或减少图片后重试") from exc
    if proc.returncode:
        raise RuntimeError(error)
    return proc.stdout


@lru_cache(maxsize=48)
def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(_FONT, size, index=1 if "Hiragino" in _FONT else 0)


def _lines(text: str, size: int, width: int, limit: int) -> tuple[list[str], ImageFont.FreeTypeFont]:
    """Fit by actual glyph width, including mixed Latin and Chinese titles."""
    for scale in range(size, 15, -2):
        font = _font(scale)
        rows = []
        remaining = text
        while remaining and len(rows) < limit:
            length = font.getlength(remaining)
            if length <= width:
                rows.append(remaining)
                remaining = ""
                break
            target = length / math.ceil(length / width)
            candidates = []
            for end in range(1, len(remaining)):
                extent = font.getlength(remaining[:end])
                if extent > width:
                    break
                if remaining[end] in "，。！？；：、,.!?;:）】》”":
                    continue
                penalty = 0 if remaining[end-1] in " ，。！？；：、,.!?;:" else scale * 2
                candidates.append((abs(target-extent) + penalty, end))
            if not candidates:
                break
            split = min(candidates)[1]
            rows.append(remaining[:split].strip())
            remaining = remaining[split:].lstrip()
        if not remaining:
            return rows, font
    raise ValueError("标题过长，请精简后再生成封面")


def _ordered_images(outputs: Path, media: list[str]) -> list[Path]:
    """Check library access once, preserving repeated frames requested by the author."""
    resolved = resolve_media(outputs, media)
    if any(path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif"}
           for path in resolved):
        raise ValueError("图集制作只接受图片，请移除视频后再制作")
    paths = dict(zip(dict.fromkeys(media), resolved, strict=True))
    return [paths[name] for name in media]


def _image(source: Path) -> Image.Image:
    try:
        with Image.open(source) as im:
            if im.width * im.height > 36_000_000:
                raise ValueError("单张图片请控制在 3600 万像素以内")
            return ImageOps.exif_transpose(im).convert("RGB")
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("无法读取配图，请更换有效的内容库图片") from exc


def _picture(source: Path | None, title: str) -> tuple[Image.Image, int]:
    top = 0
    if source:
        image = _image(source)
        bg = ImageOps.fit(image, _SIZE).filter(ImageFilter.GaussianBlur(32))
        bg = Image.blend(bg, Image.new("RGB", _SIZE, "#06151e"), .90)
        photo = ImageOps.contain(image, (656, 664), Image.Resampling.LANCZOS)
        top = 608-photo.height//2
        bg.paste(photo, ((720-photo.width)//2, top))
    else:
        bg = ImageOps.colorize(Image.linear_gradient("L").resize(_SIZE), "#174c54", "#091320")
        draw = ImageDraw.Draw(bg)
        for i in range(1, 10):
            r = i * 52
            draw.ellipse((620-r, 500-r, 620+r, 500+r), outline="#245661", width=2)
        rows, font = _lines(title, 74, 585, 5)
        for i, line in enumerate(rows):
            draw.text((62, 560+(i-(len(rows)-1)/2)*font.size*1.3), line, font=font,
                      anchor="lm", fill="#f7f5ed")
    return bg, top


def _overlay(title: str, text: str, index: int, count: int, photo_top: int) -> Image.Image:
    layer = Image.new("RGBA", _SIZE)
    draw = ImageDraw.Draw(layer)
    draw.rounded_rectangle((48, 96, 121, 104), 4, fill="#8bedc1")
    draw.text((644, 101), f"{index:02d}   /   {count:02d}", font=_font(21),
              anchor="rm", fill="#c6d6da")
    if photo_top:
        roomy = photo_top >= 440
        rows, font = _lines(title, 56 if roomy else 36, 596, 4 if roomy else 3)
        center = (photo_top + 105) // 2
        for i, line in enumerate(rows):
            y = center + (i-(len(rows)-1)/2)*font.size*1.2
            draw.text((48, y), line, font=font, anchor="lm", fill="white")
    rows, font = _lines(text, 42, 560, 3)
    for i, line in enumerate(rows):
        draw.text((335, 999+(i-(len(rows)-1)/2)*font.size*1.35), line,
                  fill="white", font=font, anchor="mm", stroke_width=2, stroke_fill="#07171e")
    draw.rounded_rectangle((48, 1110, 620, 1115), 2, fill="#53656d")
    draw.rounded_rectangle((48, 1110, 48+572*index/count, 1115), 2, fill="#8bedc1")
    return layer


def _compose(work: Path, title: str, cues: list[dict], images: list[Path], outputs: Path) -> list[dict]:
    """Encode cuts on cumulative frame boundaries so rounding never accumulates."""
    scenes, clips = [], []
    if images and len(images) > len(cues):
        # Keep every supplied image in order, even with a one-sentence narration.
        cuts = []
        for i, cue in enumerate(cues):
            first, last = (i*len(images))//len(cues), ((i+1)*len(images))//len(cues)
            span = (cue["end"]-cue["start"])/(last-first)
            for j in range(last-first):
                cuts.append(dict(cue, start=cue["start"]+j*span, end=cue["start"]+(j+1)*span))
        cues = cuts
    last_frame = 0
    for i, cue in enumerate(cues):
        source = images[i*len(images)//len(cues)] if images else None
        end = round(cue["end"] * _FPS)
        frames = end - last_frame
        if frames < 1:
            raise ValueError("口播过短，无法展示全部画面，请减少配图或增加旁白")
        last_frame = end
        scenes.append({"start": round(cue["start"], 3), "end": round(cue["end"], 3),
                       "text": cue["text"], "media": source.relative_to(outputs).as_posix() if source else ""})
        picture, top = _picture(source, title)
        overlay = _overlay(title, cue["text"], i+1, len(cues), top)
        if i == 0:
            cover = picture.copy()
            cover.paste(overlay, mask=overlay)
            cover.save(work / "cover.jpg", quality=94)
        picture.save(work / "bg.jpg", quality=95)
        overlay.save(work / "overlay.png")
        clip = f"cut-{i}.mp4"
        clips.append(f"file '{clip}'\n")
        # Only the photographic layer moves. Caption size and position stay fixed.
        zoom = f"1+0.035*on/{frames}" if source else "1"
        transform = (f"[0:v]scale=1440:2560,zoompan=z='{zoom}':x='iw/2-iw/zoom/2':"
                     f"y='ih/2-ih/zoom/2':d={frames}:s=720x1280:fps={_FPS}[bg];"
                     "[bg][1:v]overlay=0:0:repeatlast=1,scale=out_range=tv,format=yuv420p")
        _run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", "bg.jpg", "-i", "overlay.png",
              "-filter_complex", transform, "-frames:v", str(frames), "-c:v", "libx264",
              "-color_range", "tv", "-preset", "veryfast", "-crf", "19", "-threads", "4", clip], work,
             "本机视频编码失败，请确认 FFmpeg 支持 libx264 和 zoompan")
    (work / "cuts.txt").write_text("".join(clips), encoding="ascii")
    _run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "concat", "-safe", "1",
          "-i", "cuts.txt", "-i", "voice.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy",
          "-c:a", "aac", "-ar", "44100", "-b:a", "128k", "-movflags", "+faststart", "vertical.mp4"],
         work, "合并画面与旁白失败，请检查本机 FFmpeg")
    return scenes


def render_video(outputs: Path, title: str, body: str, media: list[str], *, before_commit=None) -> dict:
    """Stage privately and expose a complete project only after audio/video verification."""
    outputs = outputs.resolve()
    script = _script(body)
    title = " ".join(title.split()) or script.splitlines()[0]
    files = _ordered_images(outputs, media)
    if sys.platform != "darwin" or not Path(_FONT).is_file():
        raise RuntimeError("本机成片需要 macOS 中文音色与中文字体，未调用在线服务")
    if not all(shutil.which(tool) for tool in ("ffmpeg", "ffprobe")):
        raise RuntimeError("缺少 FFmpeg 或 FFprobe，无法生成并核验成片")
    outputs.mkdir(parents=True, exist_ok=True)
    project = "vertical-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(dir=outputs, prefix=".film-") as temp:
        work = Path(temp)
        (work / "script.txt").write_text(script, encoding="utf-8")
        _run([sys.executable, str(_TTS), "speak", "--engine", "local", "--file", "script.txt",
              "-o", "voice.wav", "--subtitle", "captions.srt"], work,
             "本机配音失败，请确认已安装普通话音色 Tingting")
        try:
            cues = parse_file(work / "captions.srt")
        except SystemExit as exc:
            raise RuntimeError("未生成可用字幕") from exc
        scenes = _compose(work, title, cues, files, outputs)
        probe = json.loads(_run(["ffprobe", "-v", "error", "-show_entries",
                                 "stream=codec_type,codec_name,width,height,duration", "-of", "json",
                                 "vertical.mp4"], work, "成片检查失败"))
        streams = {s["codec_type"]: s for s in probe["streams"]}
        video, audio = streams.get("video", {}), streams.get("audio", {})
        duration = cues[-1]["end"]
        if ((video.get("width"), video.get("height")) != _SIZE or video.get("codec_name") != "h264"
                or audio.get("codec_name") != "aac" or not all(
                    math.isclose(float(s.get("duration", 0)), duration, abs_tol=.09) for s in (video, audio))):
            raise RuntimeError("成片音画时长或编码未通过检查，请重试")
        _run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", "vertical.mp4",
              "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"], work, "成片音画无法完整解码，请重新制作")
        _verify_jpeg(work / "cover.jpg", _SIZE)
        result = {key: f"{project}/{name}" for key, name in _FILES.items()}
        result.update(title=title, duration=duration, scenes=scenes)
        (work / "scenes.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        ready = work / "ready"
        ready.mkdir()
        for filename in _FILES.values():
            (work / filename).rename(ready / filename)
        if before_commit:
            before_commit(project, ready)
        ready.rename(outputs / project)
    return result


def _pages(body: str, photo_count: int) -> list[list[str]]:
    """Paginate every paragraph without ellipsis, reserving space for ordered images."""
    paragraphs = [paragraph.strip() for paragraph in body.splitlines() if paragraph.strip()]
    if not paragraphs:
        raise ValueError("请填写图文正文")
    pages: list[list[str]] = [[]]
    font = _font(52)

    def capacity() -> int:
        return 8 if len(pages) <= photo_count else 14

    for paragraph in paragraphs:
        rows = []
        while paragraph:
            cut = min(len(paragraph), 35)
            while cut > 1 and font.getlength(paragraph[:cut]) > 888:
                cut -= 1
            while cut > 1 and cut < len(paragraph) and paragraph[cut] in "，。！？；：、,.!?;:）】》”":
                cut -= 1
            rows.append(paragraph[:cut])
            paragraph = paragraph[cut:]
        if pages[-1] and (len(rows) + len(pages[-1]) + 1 > capacity() or len(pages) < photo_count):
            pages.append([])
        if pages[-1]:
            pages[-1].append("")
        for row in rows:
            if len(pages[-1]) >= capacity():
                pages.append([])
            pages[-1].append(row)
            if len(pages) > 17:
                raise ValueError("图文超过 18 页，请精简正文或减少换行后再生成")
    while len(pages) < photo_count:
        pages.append([])
    return pages


def _draw_card(rows: list[str], source: Path | None, number: int, total: int, platform: str) -> Image.Image:
    ink, paper, accent = ("#272221", "#fffaf1", "#a63821") if platform=="xiaohongshu" else ("#f8f7f2", "#191919", "#d1fb48")
    canvas = Image.new("RGB", (1080, 1440), paper)
    draw = ImageDraw.Draw(canvas)
    draw.text((988, 96), f"{number:02d}   /   {total:02d}", font=_font(30), fill=ink, anchor="rm")
    if rows:
        midpoint = 475 if source else 704
        for i, line in enumerate(rows):
            y = midpoint + (i-(len(rows)-1)/2)*78
            draw.text((88, y), line, font=_font(52), anchor="lm", fill=ink, stroke_width=1)
    if source:
        height = 1176 if not rows else 482
        photo = ImageOps.contain(_image(source), (904, height), Image.Resampling.LANCZOS)
        center = 750 if not rows else 1050
        canvas.paste(photo, ((1080-photo.width)//2, center-photo.height//2))
    draw.line((84, 1352, 996, 1352), fill=accent, width=2)
    draw.line((84, 1352, 84+912*number/total, 1352), fill=accent, width=9)
    return canvas


def _verify_jpeg(path, size):
    try:
        with Image.open(path, formats=["JPEG"]) as image:
            if image.size != size:
                raise ValueError(f"图卡尺寸应为 {size[0]}×{size[1]}，请重新制作")
            image.load()
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("图卡文件损坏，请重新制作") from exc


def render_cards(outputs: Path, title: str, body: str, media: list[str], *,
                 platform: str = "xiaohongshu", coverTitle: str = "", accent: str = "",
                 coverStyle: str = "", coverOnly: bool = False, before_commit=None) -> dict:
    """Create a 3:4 cover and complete ordered carousel in one atomic library update."""
    outputs = outputs.resolve()
    title = " ".join(title.split()) or re.split(r"(?<=[。！？!?])|\n", body.strip())[0]
    if len(title) > 80:
        raise ValueError("请填写不超过 80 字的图文标题")
    if len(media) > 16 or len(body) > 1200:
        raise ValueError("请将素材控制在 16 张、正文控制在 1200 字以内")
    files = _ordered_images(outputs, media)
    if not Path(_FONT).is_file():
        raise RuntimeError("图文排版需要本机中文字体（冬青黑体、思源黑体或微软雅黑）")
    coverOnly = coverOnly or platform == "wechat-oa"
    pages = [[]] if coverOnly else [[]] + _pages(body, max(0, len(files)-1))
    style = coverStyle or ("poster" if platform == "douyin" else "editorial")
    project = "carousel-" + uuid.uuid4().hex
    outputs.mkdir(parents=True, exist_ok=True)
    paths = []
    with tempfile.TemporaryDirectory(dir=outputs, prefix=".carousel-") as temp:
        work = Path(temp) / "ready"
        work.mkdir()
        for i, rows in enumerate(pages):
            photo = files[i] if i < len(files) else None
            if i == 0:
                card = cover(_FONT, coverTitle.strip() or title, accent, platform, style, _image(photo) if photo else None)
            else:
                card = _draw_card(rows, photo, i+1, len(pages), platform)
            filename = f"card-{i+1:02d}.jpg"
            if platform == "wechat-oa":
                card.crop((540, 0, 1340, 800)).save(work / "share-square.jpg", quality=95, subsampling=0)
                _verify_jpeg(work / "share-square.jpg", (800, 800))
            card.save(work / filename, quality=95, subsampling=0)
            _verify_jpeg(work / filename, COVER_FRAMES[platform])
            paths.append(f"{project}/{filename}")
        if before_commit:
            before_commit(project, work)
        work.rename(outputs / project)
    if platform == "wechat-oa":
        return {"media": paths, "square": f"{project}/share-square.jpg"}
    return {"media": paths}
