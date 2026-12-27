"""Turn a versioned PDF page into a figure explanation in the local library."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from fastapi import HTTPException
from PIL import Image, ImageDraw, ImageOps
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .manuscript_video import _lines, _script, render_video

_encoder = Lock()
OPERATIONS = ("figure_card", "figure_video")


class Explanation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=60)
    version: str = Field(min_length=1, max_length=24)
    figure: str = Field(min_length=1, max_length=24)
    axes: str = Field(min_length=1, max_length=60)
    sample: str = Field(min_length=1, max_length=60)
    comparison: str = Field(min_length=1, max_length=60)
    finding: str = Field(min_length=1, max_length=60)
    limit: str = Field(min_length=1, max_length=60)
    inference: str = Field(default="", max_length=60)
    box: tuple[int, int, int, int]

    @model_validator(mode="after")
    def validate_fields(self):
        x, y, right, bottom = self.box
        if not (0 <= x < right <= 100 and 0 <= y < bottom <= 100) or min(right-x, bottom-y) < 3:
            raise ValueError("请在原页内框选，宽高至少为 3%")
        if any(not value.isprintable() for value in self.model_dump(exclude={"box"}).values()):
            raise ValueError("请使用单行纯文本")
        # The shared video renderer strips Markdown. Reject lossy conversions.
        for label, text in self.paragraphs():
            sentence = f"{label}，{text}"
            if "".join(_script(sentence).split()) != "".join(sentence.split()):
                raise ValueError("请移除讲解中的 Markdown 标记")
        return self

    def paragraphs(self):
        return [
            ("坐标", self.axes),
            ("样本与条件", self.sample),
            ("比较对象", self.comparison),
            ("原文结果", self.finding),
            ("局限", self.limit),
        ] + ([("讲解推断", self.inference)] if self.inference else [])


def illustration(content, box):
    with Image.open(BytesIO(content)) as page:
        left, top, right, bottom = (
            round(n * edge / 100) for n, edge in zip(box, page.size * 2, strict=True)
        )
        if min(right - left, bottom - top) < 24:
            raise HTTPException(422, "图框像素太少，请扩大选区")
        crop = page.crop((left, top, right, bottom)).convert("RGB")
    return ImageOps.expand(crop, border=max(3, crop.width // 160), fill="#d95421")


def card(image, draft, reference):
    canvas = Image.new("RGB", (1200, 2400), "#f4f6f5")
    draw = ImageDraw.Draw(canvas)
    y = 52

    def block(text, size, color, lines):
        nonlocal y
        rows, font = _lines(text, size, 1080, lines)
        for row in rows:
            draw.text((60, y), row, anchor="lt", font=font, fill=color)
            y += round(font.size * 1.4)

    block(draft.title, 52, "#122e33", 2)
    block(reference, 32, "#476265", 2)
    image.thumbnail((1080, 800), Image.Resampling.LANCZOS)
    canvas.paste(image, ((1200-image.width)//2, y + 24))
    y += image.height + 60
    for label, text in draft.paragraphs():
        block(label + " · " + text, 36, "#125e55" if label == "原文结果" else "#122e33", 3)
        y += 20
    if y > canvas.height:
        raise HTTPException(422, "请缩短图文说明")
    stream = BytesIO()
    canvas.crop((0, 0, 1200, y + 20)).save(stream, "PNG")
    return stream.getvalue()


def produce(content, job, page):
    draft = job.explanation
    if not draft:
        raise HTTPException(422, "请填写原图讲解")
    image = illustration(content, draft.box)
    number = page["parameters"]["原页"]
    ref = f"{draft.version} · 第 {number} 页 · {draft.figure}"
    params = {"原页": number, "原件": page["input"]["path"], "原件摘要": page["input"]["sha256"]}
    if job.operation == "figure_card":
        try:
            return card(image, draft, ref), params
        except (ValueError, OSError) as exc:
            raise HTTPException(422, "无法排版，请核对中文字体和文字长度") from exc

    if not _encoder.acquire(blocking=False):
        raise HTTPException(409, "本机正在制作讲解视频，请稍后重试")
    try:
        with TemporaryDirectory() as stage:
            work = Path(stage)
            (work / "images").mkdir()
            image.save(work / "images/figure.png")
            script = "\n".join(f"{key}，{text}" for key, text in draft.paragraphs())
            result = render_video(work, ref, script, ["images/figure.png"])
            params["字幕"] = (work / result["subtitles"]).read_text(encoding="utf8")
            return (work / result["video"]).read_bytes(), params
    except (ValueError, RuntimeError, OSError) as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        _encoder.release()
