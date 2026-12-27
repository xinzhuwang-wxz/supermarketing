"""Layout for a social or wide article cover, shared by thumbnails and final export."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFont, ImageOps

STYLES = ("editorial", "focus", "poster")
CLOSING = "、，。：；？！…,.!?;:）】》」”"


@lru_cache(maxsize=96)
def _face(path: str, size: int, serif: bool):
    song = "/System/Library/Fonts/Supplemental/Songti.ttc"
    if serif and Path(song).is_file():
        return ImageFont.truetype(song, size, index=0)
    return ImageFont.truetype(path, size, index=2 if "Hiragino" in path else 0)


def _breaks(title: str, accent: str, font, width: int) -> list[str]:
    """Keep Latin words, pronunciation units and the highlighted phrase together."""
    pattern = (
        re.escape(accent) + "|" if accent else ""
    ) + r"[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*|."
    lines = []
    for part in title.splitlines():
        row = ""
        for token in re.findall(pattern, part):
            if row and font.getlength(row + token) > width and token not in CLOSING:
                lines.append(row.rstrip())
                row = ""
            row += token if row else token.lstrip()
        if row:
            lines.append(row.rstrip())
    return lines


def _fit(path: str, title: str, accent: str, height: int, serif: bool):
    for size in range(186, 31, -4):
        font = _face(path, size, serif)
        lines = _breaks(title, accent, font, 902)
        if len(lines) * size * 1.18 <= height and all(
            font.getlength(line) <= 908 for line in lines
        ):
            return font, lines
    raise ValueError("封面标题无法完整排下，请缩短长单词或减少手动换行")


def cover(
    path: str,
    title: str,
    accent: str,
    platform: str,
    style: str,
    photo: Image.Image | None,
):
    title = "\n".join(
        " ".join(line.split()) for line in title.splitlines() if line.strip()
    )
    accent = accent.strip()
    if not title or len(title) > 80 or len(title.splitlines()) > 4:
        raise ValueError("封面标题需要 1 至 4 行，建议用一句短问句")
    if accent and (accent not in title or "\n" in accent):
        raise ValueError("强调词须完整出现在封面标题的同一行")
    if style == "plain":
        if photo is None:
            raise ValueError("请先选择一张封面主图")
        size = (1880, 800) if platform == "wechat-oa" else (1080, 1440)
        return ImageOps.fit(photo, size, method=Image.Resampling.LANCZOS)
    if style not in STYLES:
        raise ValueError("请选择封面排版")
    if platform == "wechat-oa":
        return _wide(path, title, accent, style, photo)
    red = platform == "xiaohongshu"
    paper = "#fff9ee" if red else "#f3f2e9"
    ink = "#211d1b" if red else "#111214"
    highlight = "#ffe241" if red else "#d1fb48"
    if style == "poster":
        paper, ink, highlight = (
            ("#9b3028", "#fff5df", "#ffe275")
            if red
            else ("#ff542b", "#171614", "#fffae8")
        )
    elif style == "focus":
        paper, ink = "#14171b", "#fffaf2"
    canvas = Image.new("RGB", (1080, 1440), paper)
    has_photo = photo is not None
    height = 1040 if not has_photo else 550
    font, lines = _fit(path, title, accent, height, style == "editorial" and red)
    line_h = round(font.size * 1.18)
    total = line_h * len(lines)
    top = (1360 - total) // 2
    if has_photo:
        if style == "focus":
            # Only crop relatively tall photographs. A wide interface capture needs all its edges.
            if 0.58 <= photo.width / photo.height <= 1.2:
                canvas = ImageOps.fit(
                    photo, canvas.size, method=Image.Resampling.LANCZOS
                )
                mask = Image.linear_gradient("L").resize((1080, 1440))
                mask = mask.point(lambda y: min(251, max(0, (y - 75) * 1.85)))
                canvas.paste(Image.new("RGB", canvas.size, "#060709"), mask=mask)
            else:
                fit = ImageOps.contain(
                    photo, (1000, 1190 - total), Image.Resampling.LANCZOS
                )
                canvas.paste(
                    fit, ((1080 - fit.width) // 2, (1250 - total - fit.height) // 2)
                )
            top = 1260 - total
        else:
            top = 116 if style == "poster" else 140
            y = top + total + 60
            available = 1350 - y
            if style == "poster" and 0.68 <= photo.width / photo.height <= 1.6:
                art = ImageOps.fit(
                    photo, (1080, 1440 - y), method=Image.Resampling.LANCZOS
                )
                canvas.paste(art, (0, y))
            else:
                art = ImageOps.contain(
                    photo, (964, available), Image.Resampling.LANCZOS
                )
                canvas.paste(
                    art, ((1080 - art.width) // 2, y + (available - art.height) // 2)
                )
                if style == "editorial":
                    top += max(0, (available - art.height) // 4)
    draw = ImageDraw.Draw(canvas)
    for i, row in enumerate(lines):
        x = 84
        y = top + i * line_h + line_h // 2
        start = row.find(accent) if accent else -1
        if start != -1 and style == "editorial":
            left = x + font.getlength(row[:start])
            right = x + font.getlength(row[: start + len(accent)])
            draw.polygon(
                [
                    (left - 7, y + font.size * 0.04),
                    (right + 9, y - font.size * 0.04),
                    (right + 3, y + font.size * 0.47),
                    (left - 10, y + font.size * 0.51),
                ],
                fill=highlight,
            )
        weight = max(1, font.size // 40) if style != "editorial" else 1
        draw.text((x, y), row, font=font, anchor="lm", fill=ink, stroke_width=weight)
        if style != "editorial" and start != -1:
            draw.text(
                (x + font.getlength(row[:start]), y),
                accent,
                font=font,
                anchor="lm",
                fill=highlight,
                stroke_width=weight,
            )
    return canvas


def _wide(path, title, accent, style, photo):
    """Keep the headline inside the 800 px square at the center of the 1880 px header."""
    paper, ink, mark = {
        "editorial": ("#fff8eb", "#1b2429", "#ffda57"),
        "focus": ("#112437", "#fffdf5", "#ffb260"),
        "poster": ("#ff5f37", "#171614", "#fff6dd"),
    }[style]
    canvas = Image.new("RGB", (1880, 800), paper)
    if photo is not None and style == "focus":
        canvas = ImageOps.fit(photo, canvas.size, method=Image.Resampling.LANCZOS)
        canvas.paste("#091322", (0, 0, 1880, 800), Image.new("L", canvas.size, 143))
    elif photo is not None:
        # The central square carries the whole statement. The full-width card also shows the detail.
        art = ImageOps.contain(photo, (610, 600), Image.Resampling.LANCZOS)
        canvas.paste(art, ((640 - art.width) // 2, 400 - art.height // 2))
    font, lines = _fit(path, title, accent, 710, style == "editorial")
    while max(font.getlength(row) for row in lines) > 704:
        font = _face(path, font.size - 2, style == "editorial")
    if font.size < 30:
        raise ValueError("方形分享图标题过长，请手动分行或缩短")
    draw = ImageDraw.Draw(canvas)
    if style != "focus":
        # Extend the rule into the horizontal margins; leave the source image unmarked.
        draw.line((1388, 400, 1780, 400), fill=ink, width=4)
        if not photo:
            draw.line((100, 400, 492, 400), fill=ink, width=4)
    for i, row in enumerate(lines):
        y = 400 + (i - (len(lines) - 1) / 2) * font.size * 1.23
        x = 940 - font.getlength(row) / 2
        pos = row.find(accent) if accent else -1
        if pos >= 0 and style == "editorial":
            left = x + font.getlength(row[:pos])
            draw.rectangle(
                (
                    left - 5,
                    y + font.size * 0.08,
                    left + font.getlength(accent) + 5,
                    y + font.size * 0.45,
                ),
                fill=mark,
            )
        draw.text((x, y), row, font=font, anchor="lm", fill=ink, stroke_width=1)
        if pos >= 0 and style != "editorial":
            draw.text(
                (x + font.getlength(row[:pos]), y),
                accent,
                font=font,
                anchor="lm",
                fill=mark,
                stroke_width=1,
            )
    return canvas
